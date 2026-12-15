function response(statusCode, message, features) {
  return { statusCode, body: JSON.stringify({ message, features }) };
}

export async function full({ error }) {
  return error
    ? response(500, "Nivel 1: Operación Fallida", [])
    : response(200, "Nivel 1: OK", ["transactions", "monitoring", "analytics"]);
}

export async function degraded({ error }) {
  return error
    ? response(500, "Nivel 2: Operación Limitada", [])
    : response(200, "Nivel 2: OK", ["transactions", "monitoring"]);
}

export async function minimum({ error }) {
  return error
    ? response(500, "Nivel 3: Sistema bajo mantenimiento, intente más tarde", [])
    : response(200, "Nivel 3: Operación al mínimo", ["transactions"]);
}

export const services = { 1: full, 2: degraded, 3: minimum };
