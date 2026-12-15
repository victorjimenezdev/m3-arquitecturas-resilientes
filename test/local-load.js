import http from "k6/http";
import { check } from "k6";
import exec from "k6/execution";
import { servicePort } from "../port.mjs";

// Local rehearsal only. This file does not replace the instructor's script.
export const options = {
  scenarios: {
    rehearsal: {
      executor: "constant-arrival-rate", rate: 1, timeUnit: "1s",
      duration: "6m", preAllocatedVUs: 2, gracefulStop: "3s",
    },
  },
  thresholds: {
    checks: ["rate==1"],
    dropped_iterations: ["count==0"],
    iterations: ["count>=360"],
    http_req_failed: ["rate==0"],
  },
};

const url = `http://127.0.0.1:${servicePort(__ENV.PORT)}/service`;

export default function () {
  const index = exec.scenario.iterationInTest;
  const failing = index >= 90 && index < 105;
  const expected = index < 95 ? 1 : index < 100 ? 2 : index < 110 ? 3 : index < 115 ? 2 : 1;
  const response = http.post(url, JSON.stringify({ error: failing }), {
    headers: { "Content-Type": "application/json" },
    responseCallback: http.expectedStatuses(failing ? 500 : 200),
  });
  check(response, {
    "status matches injected outcome": (r) => r.status === (failing ? 500 : 200),
    "expected service level": (r) => Number(r.headers["X-Served-Level"]) === expected,
    "message matches serving level": (r) => r.json("message").startsWith("Nivel " + expected + ":"),
  });
}
