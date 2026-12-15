import { createServer } from "node:http";
import { randomUUID } from "node:crypto";
import { initial } from "./src/health.mjs";
import { gateway } from "./src/gateway.mjs";
import { services } from "./src/services.mjs";
import { servicePort } from "./port.mjs";

const port = servicePort(process.env.PORT);
let state = initial;
const handler = gateway({
  async read() { return state; },
  async save(version, next) {
    if (state.version !== version) return false;
    state = next;
    return true;
  },
}, (level, input) => services[level](input));

createServer(async (req, res) => {
  if (req.method !== "POST" || req.url !== "/service") {
    res.writeHead(404).end();
    return;
  }
  try {
    let body = "";
    req.setEncoding("utf8");
    for await (const chunk of req) {
      body += chunk;
      if (body.length > 4096) {
        res.writeHead(413).end();
        return;
      }
    }
    const result = await handler({ body, requestContext: { requestId: randomUUID() } });
    res.writeHead(result.statusCode, { "content-type": "application/json", ...result.headers });
    res.end(result.body);
  } catch {
    res.writeHead(400).end();
  }
}).listen(port, "127.0.0.1", () => console.error(`Listening on http://127.0.0.1:${port}/service`));
