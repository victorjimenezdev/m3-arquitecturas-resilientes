export const initial = { version: 0, level: 1, history: "" };

export function observe(state, failed) {
  const history = (state.history + (failed ? "F" : "S")).slice(-20);
  const errors = history.split("F").length - 1;
  let level = state.level;
  const recovering = level > 1 && history.endsWith("SSSSS");
  if (recovering) level -= 1;
  else if (errors >= 10) level = 3;
  else if (errors >= 5 && level === 1) level = 2;

  return {
    errors,
    next: { version: state.version + 1, level, history: recovering ? "" : history },
  };
}

// A conflict retries only the observation, never the business operation.
export async function record(store, snapshot, failed) {
  let current = snapshot;
  for (let retries = 0; retries < 8; retries += 1) {
    const { errors, next } = observe(current, failed);
    if (await store.save(current.version, next)) {
      return { version: next.version, previous: current.level, next: next.level, errors, retries };
    }
    current = await store.read();
  }
  throw new Error("Health state contention");
}
