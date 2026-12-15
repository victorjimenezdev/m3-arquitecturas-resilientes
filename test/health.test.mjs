import assert from "node:assert/strict";
import test from "node:test";
import { gateway } from "../src/gateway.mjs";
import { initial, observe } from "../src/health.mjs";
import { services } from "../src/services.mjs";

function system(invoke = (level, input) => services[level](input)) {
  let state = initial;
  const logs = [];
  const call = gateway({
    async read() { return state; },
    async save(version, next) {
      if (version !== state.version) return false;
      state = next;
      return true;
    },
  }, invoke, (line) => logs.push(JSON.parse(line)));
  return { call, logs, send: (error) => call({ body: JSON.stringify({ error }) }) };
}

test("thresholds, minimum messages, recovery and service subsets", async () => {
  const { send, logs } = system();
  const responses = [];
  for (let i = 1; i <= 22; i += 1) responses.push(await send(i <= 11));
  assert.deepEqual(logs.filter((e) => e.event === "transition").map((e) => [e.version, e.previous, e.next]),
    [[5, 1, 2], [10, 2, 3], [16, 3, 2], [21, 2, 1]]);
  assert.equal(responses[10].statusCode, 500);
  assert.equal(JSON.parse(responses[10].body).message, "Nivel 3: Sistema bajo mantenimiento, intente más tarde");
  assert.equal(responses[11].statusCode, 200);
  assert.equal(JSON.parse(responses[11].body).message, "Nivel 3: Operación al mínimo");
  assert.deepEqual([11, 16, 21].map((i) => JSON.parse(responses[i].body).features.length), [1, 2, 3]);
});

test("old failures expire and an interrupted recovery must restart", () => {
  let state = initial;
  for (const result of "FFFFSSSSSSSSSSSSSSSSSSSSF") state = observe(state, result === "F").next;
  assert.equal(state.level, 1);
  for (const result of "FFFFSSSSFSSSS") state = observe(state, result === "F").next;
  assert.equal(state.level, 2);
  assert.equal(observe(state, false).next.level, 1);
});

test("invalid input cannot change health", async () => {
  const { call, logs } = system();
  for (const body of ["{", "null", "{}", '{"error":"false"}', "x".repeat(4097)]) {
    assert.equal((await call({ body })).statusCode, 400);
  }
  assert.equal(logs.length, 0);
});

test("simultaneous results are recorded once without repeating operations", async () => {
  let calls = 0;
  const { send, logs } = system(async () => {
    calls += 1;
    throw new Error("Offline");
  });
  const results = await Promise.all(Array.from({ length: 5 }, () => send(false)));
  assert.deepEqual(results.map((r) => r.statusCode), [502, 502, 502, 502, 502]);
  assert.equal(calls, 5);
  assert.equal(logs.at(-1).next, 2);
  assert.deepEqual(logs.map((e) => e.version), [1, 2, 3, 4, 5]);
});

test("unavailable state fails explicitly without inventing recovery", async () => {
  const logs = [];
  const handle = gateway({ async read() { throw new Error("Offline"); } },
    assert.fail, (line) => logs.push(JSON.parse(line)));
  assert.equal((await handle({ body: '{"error":false}' })).statusCode, 503);
  assert.equal(logs[0].event, "state_failure");
});
