import assert from "node:assert/strict";
import test from "node:test";
import { servicePort } from "../port.mjs";

test("local service and load clients share the port", () => {
  assert.equal(servicePort(), 8787);
  assert.equal(servicePort("9800"), 9800);
  assert.equal(servicePort("65535"), 65535);
  for (const value of ["", "0", "-1", "65536", "1.5", "8080/path", "8080@host"]) {
    assert.throws(() => servicePort(value), /PORT/);
  }
});
