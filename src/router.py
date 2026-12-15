"""Route once, then commit one health observation in completion order."""

import json
import os
import random
import time
from functools import lru_cache

from botocore.exceptions import BotoCoreError, ClientError

BACKEND_ERRORS = (
    BotoCoreError,
    ClientError,
    RuntimeError,
    KeyError,
    ValueError,
    TypeError,
    OSError,
)

WINDOW_MS = 60_000
HEALTHY_SAMPLES = 5
MAX_RETRIES = 6


def initial():
    return {"version": 0, "level": 1, "failures": [], "successes": 0, "last_ms": 0}


def transition(state, failed, now):
    now = max(now, state["last_ms"])
    failures = [t for t in state["failures"] if t > now - WINDOW_MS]
    successes = 0 if failed else min(HEALTHY_SAMPLES, state["successes"] + 1)
    if failed:
        failures.append(now)
    level = state["level"]
    count = len(failures)
    if count >= 10:
        level = 3
    elif count >= 5 and level == 1:
        level = 2
    elif successes >= HEALTHY_SAMPLES and (level == 3 or (level == 2 and count < 5)):
        level -= 1
        successes = 0
    return {
        "version": state["version"] + 1,
        "level": level,
        "failures": failures,
        "successes": successes,
        "last_ms": now,
    }


def parse(event):
    body = event.get("body")
    if (
        event.get("isBase64Encoded")
        or not isinstance(body, str)
        or len(body.encode()) > 4096
    ):
        raise ValueError
    obj = json.loads(body)
    if not isinstance(obj, dict) or type(obj.get("error")) is not bool:
        raise ValueError
    message = obj.get("message", "")
    if not isinstance(message, str):
        raise TypeError
    message.encode()
    return {"error": obj["error"], "message": message}


def response(code, reason):
    return {"statusCode": code, "body": json.dumps({"message": reason})}


def emit(row):
    names = {
        "Requests": "Count",
        "Failures": "Count",
        "Transitions": "Count",
        "Level": "None",
        "Latency": "Milliseconds",
        "StateFailures": "Count",
    }
    row["_aws"] = {
        "Timestamp": int(time.time() * 1000),
        "CloudWatchMetrics": [
            {
                "Namespace": "Javeriana/M3",
                "Dimensions": [["Stack"]],
                "Metrics": [
                    {"Name": k, "Unit": unit} for k, unit in names.items() if k in row
                ],
            }
        ],
    }
    row["Stack"] = os.environ.get("STACK", "local")
    print(json.dumps(row, separators=(",", ":")))


def route(event, backend, clock=lambda: int(time.time() * 1000), log=emit):
    try:
        data = parse(event)
    except (ValueError, TypeError, RecursionError):
        return response(
            400, "Expected JSON with boolean error and optional string message"
        )
    started = time.monotonic()
    request_id = event.get("requestContext", {}).get("requestId", "local")
    try:
        state = backend.read()
        served = state["level"]
        try:
            reply = backend.invoke(served, data)
            if reply["statusCode"] not in (200, 500) or not isinstance(
                json.loads(reply["body"])["message"], str
            ):
                raise ValueError
            unavailable = False
        except BACKEND_ERRORS:
            unavailable = True
            reply = response(
                502,
                "Nivel 3: Sistema bajo mantenimiento, intente más tarde"
                if served == 3
                else "Service unavailable",
            )
        failed = reply["statusCode"] >= 500
        for attempt in range(MAX_RETRIES + 1):
            updated = transition(state, failed, clock())
            if backend.save(state["version"], updated):
                break
            if attempt == MAX_RETRIES:
                raise RuntimeError("State contention")
            time.sleep(random.uniform(0.002, 0.006) * 2**attempt)
            state = backend.read()
    except BACKEND_ERRORS as exc:
        log(
            {
                "event": "state_failure",
                "request_id": request_id,
                "StateFailures": 1,
                "Requests": 1,
                "Failures": 1,
                "reason": type(exc).__name__,
            }
        )
        return response(503, "Health state unavailable")
    changed = state["level"] != updated["level"]
    log(
        {
            "event": "transition" if changed else "request",
            "request_id": request_id,
            "version": updated["version"],
            "served": served,
            "previous": state["level"],
            "Level": updated["level"],
            "errors_60s": len(updated["failures"]),
            "successes": updated["successes"],
            "status": reply["statusCode"],
            "injected": data["error"],
            "unavailable": unavailable,
            "retries": attempt,
            "Requests": 1,
            "Failures": int(failed),
            "Transitions": int(changed),
            "StateFailures": 0,
            "Latency": round((time.monotonic() - started) * 1000, 2),
        }
    )
    return {
        **reply,
        "headers": {
            "content-type": "application/json; charset=utf-8",
            "x-served-level": str(served),
            "x-next-level": str(updated["level"]),
            "x-state-version": str(updated["version"]),
            "x-errors": str(len(updated["failures"])),
            "x-request-id": request_id,
        },
    }


class AWS:
    def __init__(self):
        import boto3
        from botocore.config import Config

        self.db = boto3.client(
            "dynamodb",
            config=Config(
                connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 1}
            ),
        )
        self.functions = boto3.client(
            "lambda",
            config=Config(
                connect_timeout=1, read_timeout=5, retries={"total_max_attempts": 1}
            ),
        )
        self.table = os.environ["TABLE"]

    def read(self):
        item = self.db.get_item(
            TableName=self.table, Key={"id": {"S": "health"}}, ConsistentRead=True
        ).get("Item")
        if item is None:
            return initial()
        return json.loads(item["state"]["S"])

    def save(self, version, state):
        try:
            self.db.put_item(
                TableName=self.table,
                Item={
                    "id": {"S": "health"},
                    "v": {"N": str(state["version"])},
                    "state": {"S": json.dumps(state, separators=(",", ":"))},
                },
                ConditionExpression="attribute_not_exists(id) OR v = :expected"
                if not version
                else "v = :expected",
                ExpressionAttributeValues={":expected": {"N": str(version)}},
            )
            return True
        except self.db.exceptions.ConditionalCheckFailedException:
            return False

    def invoke(self, level, data):
        invoked = self.functions.invoke(
            FunctionName=os.environ[f"LEVEL_{level}"], Payload=json.dumps(data).encode()
        )
        if invoked.get("FunctionError"):
            raise RuntimeError("Lambda invocation failed")
        return json.loads(invoked["Payload"].read())


@lru_cache(maxsize=1)
def backend():
    return AWS()


def handler(event, context):
    return route(event, backend())
