// Finder の最小 PATH が Python 3.9 を選び、全 API が 500 になる事故を防ぐ。
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createServer } from "node:net";
import { dirname, isAbsolute, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { resolvePython } from "../web/python-runtime.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const env = { ...process.env, PATH: "/usr/bin:/bin:/usr/sbin:/sbin" };
delete env.KEIBA_PYTHON;
const python = resolvePython(env);
assert.ok(isAbsolute(python.executable));
assert.match(python.version, /^3\.14\./);
assert.equal(resolvePython({ ...env, KEIBA_PYTHON: python.executable }).executable, python.executable);
assert.throws(() => resolvePython({ ...env, KEIBA_PYTHON: "/no/such/keiba-python" }), /KEIBA_PYTHON/);
assert.throws(() => resolvePython({ ...env, KEIBA_PYTHON: "/usr/bin/python3" }), /Python 3\.14/);

const reserve = createServer();
reserve.listen(0, "127.0.0.1");
await once(reserve, "listening");
const port = reserve.address().port;
await new Promise((ok, fail) => reserve.close((e) => e ? fail(e) : ok()));

const child = spawn(process.execPath, ["web/server.mjs"], {
  cwd: ROOT, env: { ...env, PORT: String(port) }, stdio: ["ignore", "pipe", "pipe"],
});
let output = "", errors = "";
child.stderr.on("data", (s) => { errors += s; });
const exited = once(child, "exit");
try {
  await new Promise((ok, fail) => {
    const timer = setTimeout(() => fail(new Error(`server startup timed out: ${errors}`)), 15000);
    const done = (f, value) => { clearTimeout(timer); f(value); };
    child.once("error", (e) => done(fail, e));
    child.once("exit", (code) => done(fail, new Error(`server exited ${code}: ${errors}`)));
    child.stdout.on("data", (s) => { output += s; if (output.includes(`http://127.0.0.1:${port}`)) done(ok); });
  });
  for (const path of ["/", "/api/saved", "/api/rules"]) {
    const response = await fetch(`http://127.0.0.1:${port}${path}`, { signal: AbortSignal.timeout(15000) });
    assert.equal(response.status, 200, `${path}: ${await response.clone().text()}`);
    if (path === "/") assert.match(await response.text(), /app\.js/);
    else {
      const data = await response.json();
      assert.ok(!data.error, `${path}: ${JSON.stringify(data)}`);
      assert.ok(Array.isArray(path === "/api/saved" ? data.races : data.rules));
    }
  }
  assert.match(output, /Python 3\.14\./);
  console.log(JSON.stringify({ status: "PASS", minimal_path: env.PATH, python,
    http_200: ["/", "/api/saved", "/api/rules"], invalid_explicit_python_rejected: true }));
} finally {
  if (child.exitCode === null) child.kill("SIGTERM");
  await exited;
}
