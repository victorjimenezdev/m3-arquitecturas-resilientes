"""Three stateless workloads. Each Lambda has a distinct handler."""

import hashlib
import json
from collections import Counter


def result(status, message, **data):
    return {
        "statusCode": status,
        "body": json.dumps({"message": message, **data}, ensure_ascii=False),
    }


def transaction(event):
    return hashlib.sha256(event["message"].encode()).hexdigest()


def full(event, context):
    if event["error"]:
        return result(500, "Nivel 1: Operación Fallida")
    counts = Counter(event["message"])
    return result(
        200,
        "Nivel 1: OK",
        receipt=transaction(event),
        monitoring={"characters": len(event["message"])},
        analytics={
            "distinct": len(counts),
            "most_frequent_count": max(counts.values(), default=0),
        },
    )


def degraded(event, context):
    if event["error"]:
        return result(500, "Nivel 2: Operación Limitada")
    return result(200, "Nivel 2: OK", receipt=transaction(event))


def minimum(event, context):
    if event["error"]:
        return result(500, "Nivel 3: Sistema bajo mantenimiento, intente más tarde")
    return result(200, "Nivel 3: Operación al mínimo")
