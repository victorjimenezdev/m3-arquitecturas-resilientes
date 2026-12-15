"""Behavioral checks without network access or AWS credentials."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock, patch

import infra
from lab import MINIMUM, fail_at, verify
from local import Memory, local_call
from src import router


def invoke(store, failed, now=0, log=None):
    return local_call(
        store,
        json.dumps({"error": failed, "message": "demo"}),
        clock=lambda: now,
        log=log if log is not None else lambda _: None,
    )


class HealthTest(unittest.TestCase):
    def test_window_boundary(self):
        state = router.initial()
        for i in range(5):
            state = router.transition(state, True, 1000 * i)
            self.assertEqual(state["level"], 2 if i == 4 else 1)
        for i in range(5):
            state = router.transition(state, False, 5000 + 1000 * i)
        self.assertEqual(state["level"], 2)
        self.assertEqual(router.transition(state, False, 59999)["level"], 2)
        self.assertEqual(router.transition(state, False, 60000)["level"], 1)

    def test_clock_and_recovery(self):
        state = router.initial()
        for _ in range(10):
            state = router.transition(state, True, 200)
        self.assertEqual(state["level"], 3)
        self.assertEqual(router.transition(state, False, 100)["last_ms"], 200)
        for i in range(10):
            state = router.transition(state, False, 61000 + 3000 * i)
            self.assertEqual(state["level"], 3 if i < 4 else 2 if i < 9 else 1)

    def test_interrupted_recovery(self):
        s = {**router.initial(), "level": 2, "successes": 4}
        s = router.transition(s, True, 1000)
        self.assertEqual(s["successes"], 0)
        for _ in range(4):
            s = router.transition(s, False, 2000)
        self.assertEqual(s["level"], 2)

    def test_invalid_payloads(self):
        store = Memory()
        for value in (
            "[]",
            "null",
            "x",
            "{}",
            '{"error":1}',
            '{"error":false,"message":1}',
            "x" * 4097,
        ):
            self.assertEqual(local_call(store, value)["statusCode"], 400)
        self.assertEqual(store.state["version"], 0)

    def test_capabilities_and_minimum_messages(self):
        store = Memory()
        full = json.loads(invoke(store, False)["body"])
        for _ in range(5):
            invoke(store, True)
        degraded = json.loads(invoke(store, False)["body"])
        self.assertEqual(full["receipt"], degraded["receipt"])
        self.assertIn("analytics", full)
        self.assertNotIn("analytics", degraded)
        for _ in range(5):
            invoke(store, True)
        for failure in (False, True):
            result = invoke(store, failure)
            self.assertEqual(json.loads(result["body"]), {"message": MINIMUM[failure]})
            self.assertEqual(result["statusCode"], 500 if failure else 200)

    def test_service_unavailable(self):
        store = Memory()
        store.invoke = Mock(side_effect=TimeoutError)
        rows = []
        self.assertEqual(invoke(store, False, log=rows.append)["statusCode"], 502)
        self.assertTrue(rows[0]["unavailable"])
        self.assertFalse(rows[0]["injected"])
        self.assertEqual(rows[0]["Failures"], 1)

    def test_state_failure(self):
        store = Memory()
        store.read = Mock(side_effect=TimeoutError)
        store.invoke = Mock()
        rows = []
        self.assertEqual(invoke(store, False, log=rows.append)["statusCode"], 503)
        self.assertEqual(rows[0]["StateFailures"], 1)
        store.invoke.assert_not_called()

    def test_concurrent_version_conflict(self):
        store = Memory()
        barrier = Barrier(2)
        run = store.invoke

        def synchronize(level, data):
            barrier.wait(timeout=3)
            return run(level, data)

        store.invoke = Mock(side_effect=synchronize)
        rows = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: invoke(store, True, log=rows.append), range(2)))
        self.assertEqual(store.state["version"], 2)
        self.assertEqual(store.invoke.call_count, 2)
        self.assertEqual(sum(row["retries"] for row in rows), 1)

    @patch("src.router.time.sleep")
    def test_conflict_exhaustion(self, sleep):
        store = Memory()
        store.save = Mock(return_value=False)
        store.invoke = Mock(wraps=store.invoke)
        result = invoke(store, False)
        self.assertEqual(result["statusCode"], 503)
        self.assertEqual(sleep.call_count, router.MAX_RETRIES)
        store.invoke.assert_called_once()

    def test_teacher_pattern(self):
        for interval in (3000, 3200, 3700):
            rows = []
            store = Memory()
            for i in range(140):
                reply = invoke(store, fail_at(i), i * interval)
                h = reply["headers"]
                rows.append(
                    {
                        "iteration": i + 1,
                        "id": h["x-request-id"],
                        "errors": int(h["x-errors"]),
                        "status": reply["statusCode"],
                        "served": int(h["x-served-level"]),
                        "next": int(h["x-next-level"]),
                        "version": int(h["x-state-version"]),
                        "error": fail_at(i),
                        "message": json.loads(reply["body"])["message"],
                    }
                )
            self.assertEqual(verify(rows)["injected"], 35)
            self.assertEqual(
                [sum(r["error"] for r in rows[n : n + 20]) for n in range(0, 140, 20)],
                [5, 0, 15, 0, 15, 0, 0],
            )
            for n, field, value in [
                (0, "errors", 2),
                (4, "next", 1),
                (5, "message", "bad"),
                (9, "next", 1),
                (45, "version", 1),
            ]:
                case = rows.copy()
                case[n] = {**rows[n], field: value}
                with self.assertRaises(ValueError):
                    verify(case)
            rows[55]["message"] = "bad"
            with self.assertRaises(ValueError):
                verify(rows)

    def test_metric_contract(self):
        with patch("builtins.print") as output:
            local_call(Memory(), '{"error":false,"message":"private"}')
        line = output.call_args.args[0]
        self.assertNotIn("private", line)
        record = json.loads(line)
        schema = record["_aws"]["CloudWatchMetrics"][0]
        self.assertEqual(schema["Namespace"], "Javeriana/M3")
        self.assertEqual(schema["Dimensions"], [["Stack"]])
        self.assertEqual(
            {m["Name"] for m in schema["Metrics"]},
            {
                "Requests",
                "Failures",
                "Transitions",
                "StateFailures",
                "Latency",
                "Level",
            },
        )
        for metric in schema["Metrics"]:
            self.assertIsInstance(record[metric["Name"]], (int, float))

    def test_reject_script_and_wrong_capabilities(self):
        from lab import capabilities, original

        with self.assertRaisesRegex(ValueError, "script hash"):
            original(Mock(read_bytes=lambda: b"changed"), Mock())
        with self.assertRaisesRegex(ValueError, "capabilities"):
            capabilities({"message": "bad", "receipt": "wrong"}, {"error": False}, 3)

    def test_template(self):
        resources = infra.build()["Resources"]
        self.assertEqual(
            resources["Route"]["Properties"]["AuthorizationType"], "AWS_IAM"
        )
        self.assertEqual(
            resources["Route"]["Properties"]["RouteKey"], "POST /service-api"
        )
        self.assertEqual(resources["Stage"]["Properties"]["StageName"], "prod")
        self.assertEqual(
            sum(r["Type"] == "AWS::Lambda::Function" for r in resources.values()), 4
        )
        for key in ("Router", "Minimum", "Full", "Degraded"):
            props = resources[key]["Properties"]
            self.assertIn(
                "def " + props["Handler"].split(".")[1] + "(", props["Code"]["ZipFile"]
            )
        self.assertTrue(
            all(
                r["Properties"]["RetentionInDays"] == 7
                for r in resources.values()
                if r["Type"] == "AWS::Logs::LogGroup"
            )
        )
