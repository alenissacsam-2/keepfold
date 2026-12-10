# keepfold-client (TypeScript)

A TypeScript client for the Keepfold team server's REST API. It uses `fetch` and has no runtime dependencies. Not published: use it from this repo.

```ts
import { KeepfoldClient, KeepfoldError } from "./src/index.ts";

const c = new KeepfoldClient("https://team.example.com:8443", token);
const hits = (await c.find("merger plan", { limit: 5 })).hits;
const page = await c.read("@hr/some-page");
await c.add("note", "Q3 plan", { space: "hr" });
```

Every method resolves to the tool's `result` object. A failed call rejects with `KeepfoldError` (`code`, `message`, `status`; status 0 means no answer).

The client refuses a base URL that is not `https`, unless the host is `localhost`, `127.0.0.1` or `::1`. It never follows a redirect, and the token is never in `toString`, `JSON.stringify` or an error message.

A team server uses its own certificate authority. Set `NODE_EXTRA_CA_CERTS=ca.pem` for Node, or pass your own `fetch` in the options.

Scripts (`npm install` once, to get `typescript`): `npm run check` (types), `npm run build`, `npm test` (`node --test`, Node 22.6 or newer).
