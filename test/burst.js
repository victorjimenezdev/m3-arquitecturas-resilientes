import http from "k6/http";
import { check } from "k6";

import { servicePort } from "../port.mjs";

const url = `http://127.0.0.1:${servicePort(__ENV.PORT)}/service`;
export const options = {
  vus: 1,
  iterations: 1,
  batch: 10,
  batchPerHost: 10,
  thresholds: {
    checks: ["rate==1"],
    http_reqs: ["count==31"],
    http_req_failed: ["rate==0"],
  },
};

function burst(count, error, level, next) {
  const requests = Array.from({ length: count }, () => ({
    method: "POST",
    url,
    body: JSON.stringify({ error }),
    params: {
      headers: { "Content-Type": "application/json" },
      responseCallback: http.expectedStatuses(error ? 500 : 200),
    },
  }));
  const responses = http.batch(requests);
  for (const response of responses) {
    check(response, {
      "expected HTTP status": r => r.status === (error ? 500 : 200),
      "expected service level": r => Number(r.headers["X-Served-Level"]) === level,
      "message matches the active level": r => r.json("message").startsWith("Nivel " + level + ":"),
    });
  }
  const changes = responses.filter(r => Number(r.headers["X-Next-Level"]) === next);
  check(changes, {
    "expected transitions per batch": rows => rows.length === (level === next ? count : 1),
  });
}

export default function () {
  burst(5, true, 1, 2);
  burst(5, true, 2, 3);
  burst(10, true, 3, 3);
  burst(5, false, 3, 2);
  burst(5, false, 2, 1);
  burst(1, false, 1, 1);
}
