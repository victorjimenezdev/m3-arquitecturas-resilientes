import { record } from "./health.mjs";
import { minimum } from "./services.mjs";

function parse(event) {
  if (event.isBase64Encoded || typeof event.body !== "string" || event.body.length > 4096) return null;
  try {
    const input = JSON.parse(event.body);
    return typeof input?.error === "boolean" ? { error: input.error } : null;
  } catch {
    return null;
  }
}

export function gateway(store, invoke, log = console.log) {
  return async (event) => {
    const input = parse(event);
    const id = event.requestContext?.requestId;
    if (!input) return { statusCode: 400, body: JSON.stringify({ message: "Expected a boolean error field" }) };

    const start = Date.now();
    try {
      const snapshot = await store.read();
      let result;
      let unavailable = false;
      try {
        result = await invoke(snapshot.level, input);
        if (![200, 500].includes(result?.statusCode) || typeof result.body !== "string") {
          throw new Error("Invalid upstream response");
        }
      } catch {
        unavailable = true;
        result = snapshot.level === 3
          ? await minimum({ error: true })
          : { statusCode: 502, body: JSON.stringify({ message: "Service unavailable" }) };
      }
      const change = await record(store, snapshot, result.statusCode >= 500);
      const metrics = {
        id, ...change, served: snapshot.level, status: result.statusCode,
        unavailable, elapsedMs: Date.now() - start,
      };
      log(JSON.stringify({ event: change.previous === change.next ? "request" : "transition", ...metrics }));
      return {
        ...result,
        headers: {
          "content-type": "application/json",
          "x-served-level": String(snapshot.level),
          "x-next-level": String(change.next),
        },
      };
    } catch (error) {
      log(JSON.stringify({ event: "state_failure", id, type: error.name }));
      return { statusCode: 503, body: JSON.stringify({ message: "Health state unavailable" }) };
    }
  };
}
