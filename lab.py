"""Replay the classroom load, or run the verified original through loopback TLS."""

import argparse
import hashlib
import ipaddress
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import boto3
import urllib3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from local import Handler, Memory, local_call

SHA256 = "6d0c5af94c0f82ed27e136d7d15375255f374ab9d22ce366f2f530a84001943e"
PATH = "/prod/service-api"
MINIMUM = {
    True: "Nivel 3: Sistema bajo mantenimiento, intente más tarde",
    False: "Nivel 3: Operación al mínimo",
}


def fail_at(i):
    return i % 20 < {0: 5, 2: 15, 4: 15}.get(i // 20, 0)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def capabilities(body, data, level):
    expected = {"message"}
    if not data["error"] and level in (1, 2):
        expected.add("receipt")
        message = data.get("message", "")
        require(
            body.get("receipt") == hashlib.sha256(message.encode()).hexdigest(),
            "Bad receipt",
        )
        if level == 1:
            expected.update(("monitoring", "analytics"))
            require(
                body.get("monitoring") == {"characters": len(message)}
                and body.get("analytics", {}).get("distinct") == len(set(message)),
                "Bad analysis",
            )
    require(set(body) == expected, "Incorrect capabilities")


def verify(rows):
    require(
        len(rows) == 140,
        f"Expected 140 responses, got {len(rows)}. Check k6 maxDuration.",
    )
    require(
        rows[0]["served"] == 1 and rows[0]["version"] >= 1, "Invalid starting state"
    )
    messages = {
        1: {True: "Nivel 1: Operación Fallida", False: "Nivel 1: OK"},
        2: {True: "Nivel 2: Operación Limitada", False: "Nivel 2: OK"},
        3: MINIMUM,
    }
    changes = []
    streak = 0
    count = 0
    for i, row in enumerate(rows):
        failure = fail_at(i)
        require(
            row["error"] == failure and row["status"] == (500 if failure else 200),
            f"Unexpected status or input at {i + 1}",
        )
        if i:
            require(
                row["served"] == rows[i - 1]["next"]
                and row["version"] == rows[i - 1]["version"] + 1,
                "Other traffic or state loss",
            )
        served = row["served"]
        require(
            served in messages and row["message"] == messages[served][failure],
            f"Bad message at {i + 1}",
        )
        require(
            row["iteration"] == i + 1 and bool(row["id"]), "Missing trace information"
        )
        require(
            int(failure) <= row["errors"] <= count + int(failure),
            "Unexpected error counter",
        )
        count = row["errors"]
        streak = 0 if failure else streak + 1
        target = served
        if count >= 10:
            target = 3
        elif served == 1 and count >= 5:
            target = 2
        elif served > 1 and streak >= 5 and count < (served - 1) * 5:
            target -= 1
            streak = 0
        require(row["next"] == target, f"Wrong transition at {i + 1}")
        if row["served"] != row["next"]:
            changes.append([i + 1, row["served"], row["next"]])
    expected = [(1, 2), (2, 1)] + [(1, 2), (2, 3), (3, 2), (2, 1)] * 2
    require(
        [(a, b) for _, a, b in changes] == expected, "Unexpected transition sequence"
    )
    require(
        [n for n, a, b in changes if a < b] == [5, 45, 50, 85, 90], "Late degradation"
    )
    require(rows[-1]["served"] == 1 and rows[-1]["next"] == 1, "Recovery incomplete")
    require(
        all(
            any(r["served"] == 3 and r["error"] == f for r in rows)
            for f in (True, False)
        ),
        "Missing minimum cases",
    )
    return {
        "requests": len(rows),
        "injected": sum(r["error"] for r in rows),
        "transitions": changes,
        "final": rows[-1]["next"],
    }


class Cloud:
    def __init__(self, profile, region, stack):
        session = boto3.Session(profile_name=profile, region_name=region)
        desc = session.client("cloudformation").describe_stacks(StackName=stack)[
            "Stacks"
        ][0]
        self.url = next(
            x["OutputValue"] for x in desc["Outputs"] if x["OutputKey"] == "Endpoint"
        )
        host = urlsplit(self.url).hostname or ""
        require(
            re.fullmatch(
                r"[a-z0-9]+\.execute-api\." + re.escape(region) + r"\.amazonaws\.com",
                host,
            )
            and self.url == "https://" + host + PATH,
            "Unexpected stack endpoint",
        )
        self.region = region
        self.credentials = session.get_credentials()
        self.http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=5, read=28))

    def post(self, body, signed=True):
        request = AWSRequest(
            method="POST",
            url=self.url,
            data=body.encode(),
            headers={"Content-Type": "application/json"},
        )
        if signed:
            SigV4Auth(
                self.credentials.get_frozen_credentials(), "execute-api", self.region
            ).add_auth(request)
        reply = self.http.request(
            "POST",
            self.url,
            body=request.data,
            headers=dict(request.headers),
            redirect=False,
            retries=False,
        )
        return {
            "statusCode": reply.status,
            "headers": {
                k.lower(): v
                for k, v in reply.headers.items()
                if k.lower().startswith("x-")
            },
            "body": reply.data.decode(),
        }


def simulate(post):
    for i in range(140):
        post(json.dumps({"error": fail_at(i), "message": "Training payload"}))


def original(source, post):
    raw = source.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == SHA256, "Unexpected script hash")
    url = urlsplit(re.search(r"const url = '([^']+)'", raw.decode()).group(1))
    require(url.path == PATH and url.scheme == "https", "Unexpected route")
    with (
        tempfile.TemporaryDirectory() as tmp,
        HTTPServer(("127.0.0.1", 0), Handler) as server,
    ):
        root = Path(tmp)
        key = root / "key.pem"
        cert = root / "cert.pem"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        server.invoke = post
        addr = "127.0.0.1:" + str(server.server_port)
        config = root / "config.json"
        config.write_text(
            json.dumps({"hosts": {url.hostname: addr, url.hostname + ":443": addr}})
        )
        script = root / "reto3.js"
        script.write_bytes(raw)
        cmd = [
            shutil.which("k6") or "k6",
            "run",
            "--quiet",
            "--no-usage-report",
            "--insecure-skip-tls-verify",
            "--config",
            str(config),
        ]
        blocked = list(
            ipaddress.ip_network("0.0.0.0/0").address_exclude(
                ipaddress.ip_network("127.0.0.0/8")
            )
        )
        for net in [*blocked, "::/0"]:
            cmd.extend(["--blacklist-ip", str(net)])
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run(
                [*cmd, str(script)],
                check=True,
                cwd=tmp,
                env={"PATH": os.environ["PATH"], "HOME": tmp},
            )
        finally:
            server.shutdown()
            thread.join()
        require(source.read_bytes() == raw == script.read_bytes(), "Script changed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--stack", default="javeriana-m3")
    parser.add_argument("--script", type=Path)
    parser.add_argument("--output", type=Path, default=Path("build/events.ndjson"))
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.verify:
        if args.script or args.smoke or args.profile:
            parser.error("Verification only uses a saved trace")
        with args.verify.open(encoding="utf8") as saved:
            print(json.dumps(verify([json.loads(line) for line in saved])))
        return
    if args.profile and not (args.script or args.smoke):
        parser.error("Use --script for AWS or request --smoke")
    if args.smoke and args.script:
        parser.error("Choose one run mode")
    rows = []
    store = Memory()
    cloud = Cloud(args.profile, args.region, args.stack) if args.profile else None
    if cloud:
        require(
            cloud.post('{"error":false}', signed=False)["statusCode"] == 403,
            "Unsigned request was not denied",
        )
        require(cloud.post("{}")["statusCode"] == 400, "Invalid input was not denied")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as out:

        def post(body):
            start = time.monotonic()
            if cloud:
                result = cloud.post(body)
            else:
                now = int(time.time() * 1000) if args.script else len(rows) * 3000
                result = local_call(store, body, clock=lambda: now, log=lambda _: None)
            h = result.get("headers", {})
            payload = json.loads(result["body"])
            row = {
                "iteration": len(rows) + 1,
                "error": json.loads(body)["error"],
                "status": result["statusCode"],
                "message": payload.get("message", ""),
                "ms": round((time.monotonic() - start) * 1000, 2),
                "id": h.get("x-request-id"),
            }
            for field, header in [
                ("served", "x-served-level"),
                ("next", "x-next-level"),
                ("version", "x-state-version"),
                ("errors", "x-errors"),
            ]:
                row[field] = int(h.get(header, -1))
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            if not args.script:
                print(json.dumps(row, ensure_ascii=False), flush=True)
            if row["status"] in (200, 500):
                capabilities(payload, json.loads(body), row["served"])
            return {**result, "headers": {"content-type": "application/json", **h}}

        if args.smoke:
            post('{"error":false,"message":"M3"}')
            require(
                rows[0]["status"] == 200 and rows[0]["served"] == 1,
                "Expected full service",
            )
            return
        if args.script:
            original(args.script, post)
        else:
            simulate(post)
    print(json.dumps(verify(rows)))


if __name__ == "__main__":
    main()
