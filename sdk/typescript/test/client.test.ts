// Runs with `node --test test/` (Node 22.6+ strips the types). A stub server on 127.0.0.1 speaks the
// REST shapes of rest.py; the Python tests cover the real server.
import assert from "node:assert/strict";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, test } from "node:test";
import { KeepfoldClient, KeepfoldError } from "../src/index.ts";

const TOKEN = "kft_secret_token_value";
const seen: { method?: string; url?: string; auth?: string; client?: string; body?: string }[] = [];
let srv: http.Server;
let base: string;

before(async () => {
  srv = http.createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      seen.push({ method: req.method, url: req.url, auth: req.headers.authorization, client: req.headers["x-keepfold-client"] as string, body });
      const send = (s: number, o: unknown) => {
        res.writeHead(s, { "content-type": "application/json" });
        res.end(JSON.stringify(o));
      };
      const err = (s: number, code: string) => send(s, { error: { code, message: `m-${code}` } });
      if (req.headers.authorization !== `Bearer ${TOKEN}`) return err(401, "unauthorized");
      const u = req.url ?? "";
      if (u === "/api/v1/me") return send(200, { user_id: "u1", role: "member", read: ["hr"], write: [] });
      if (u.startsWith("/api/v1/find?")) return send(200, { result: { hits: [], q: new URL(u, "http://x").searchParams.get("q") } });
      if (u.startsWith("/api/v1/pages/")) return u.endsWith("missing") ? err(404, "not_found") : send(200, { result: { id: decodeURIComponent(u.slice(14)) } });
      if (u === "/api/v1/tools/keepfold_add") return send(200, { result: { status: "queued", got: JSON.parse(body) } });
      if (u === "/api/v1/tools/keepfold_log") return send(200, { result: { ok: true } });
      if (u === "/api/v1/tools/forbidden") return err(403, "not_allowed");
      if (u === "/api/v1/tools/bad") return err(400, "invalid_argument");
      if (u === "/api/v1/tools/big") return err(413, "too_large");
      if (u === "/api/v1/tools/slow") return err(429, "rate_limited");
      if (u === "/api/v1/tools/redirect") {
        res.writeHead(302, { location: "http://127.0.0.1:1/steal" });
        return res.end();
      }
      err(404, "not_found");
    });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${(srv.address() as AddressInfo).port}`;
});
after(() => srv.close());

const client = (o = {}) => new KeepfoldClient(base, TOKEN, { clientName: "claude-ai", ...o });

test("me, find, read, add, log, call", async () => {
  const c = client();
  assert.deepEqual(await c.me(), { user_id: "u1", role: "member", read: ["hr"], write: [] });
  assert.equal((await c.find("a b&c", { limit: 3, space: "hr" })).q, "a b&c");
  assert.ok(seen.at(-1)?.url?.includes("limit=3") && seen.at(-1)?.url?.includes("space=hr"));
  assert.equal((await c.read("@hr/page-1")).id, "@hr/page-1");
  assert.ok(seen.at(-1)?.url?.endsWith("/pages/@hr/page-1"));
  const added = await c.add("note", "T", { space: "hr" });
  assert.deepEqual(added.got, { space: "hr", kind: "note", title: "T" });
  await c.log("journal", { text: "x" });
  assert.equal(seen.at(-1)?.url, "/api/v1/tools/keepfold_log");
  assert.equal(seen.at(-1)?.auth, `Bearer ${TOKEN}`);
  assert.equal(seen.at(-1)?.client, "claude-ai");
});

test("error mapping", async () => {
  const c = client();
  const cases: [() => Promise<unknown>, number, string][] = [
    [() => c.call("bad"), 400, "invalid_argument"],
    [() => c.call("forbidden"), 403, "not_allowed"],
    [() => c.read("missing"), 404, "not_found"],
    [() => c.call("big"), 413, "too_large"],
    [() => c.call("slow"), 429, "rate_limited"],
    [() => new KeepfoldClient(base, "kft_wrong").me(), 401, "unauthorized"],
  ];
  for (const [run, status, code] of cases) {
    await assert.rejects(run, (e: unknown) => e instanceof KeepfoldError && e.status === status && e.code === code);
  }
});

test("https rule", () => {
  for (const u of ["http://team.example.com", "http://10.0.0.5", "ftp://x", "nope"]) {
    assert.throws(() => new KeepfoldClient(u, TOKEN), (e: Error) => !e.message.includes(TOKEN));
  }
  for (const u of ["http://localhost:1", "http://127.0.0.1", "http://[::1]:9", "https://team.example.com"]) {
    new KeepfoldClient(u, TOKEN);
  }
  for (const bad of ["", "a b", "tok\r\nX: y"]) assert.throws(() => new KeepfoldClient("https://x.example", bad));
});

test("the token never shows", async () => {
  const c = client();
  assert.ok(!String(c).includes(TOKEN) && !JSON.stringify(c).includes(TOKEN));
  const e = await c.call("bad").catch((x: unknown) => x as Error);
  assert.ok(!String(e.message).includes(TOKEN));
  const down = await new KeepfoldClient("http://127.0.0.1:1", TOKEN, { timeoutMs: 2000 }).me().catch((x: unknown) => x as KeepfoldError);
  assert.equal(down.status, 0);
  assert.ok(!down.message.includes(TOKEN));
});

test("a redirect is not followed", async () => {
  const c = new KeepfoldClient(base, TOKEN);
  await assert.rejects(c.call("redirect"), (e: unknown) => e instanceof KeepfoldError && e.status === 302);
});
