import { spawnSync } from "node:child_process";
import { servicePort } from "../port.mjs";

const port = servicePort(process.env.PORT);
const result = spawnSync("k6", ["run", "--quiet", "-e", "PORT=" + port, process.argv[2]], {
  stdio: "inherit",
  env: { K6_NO_USAGE_REPORT: "true", ...process.env },
});
if (result.error) console.error(result.error.message);
process.exitCode = result.status ?? 1;
