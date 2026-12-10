/**
 * Client for the Keepfold team server's REST API. Uses `fetch` only. The token goes into one
 * header and nowhere else: not in `toString`, `JSON.stringify`, `util.inspect` or an error, and a
 * redirect is never followed (it would resend the Authorization header).
 */

export type Result = Record<string, unknown>;

export interface FindOptions {
  limit?: number;
  where?: string;
  since?: string;
  until?: string;
  source?: string;
  space?: string;
}

export interface Me {
  user_id: string;
  role: string;
  read: string[];
  write: string[];
}

export interface ClientOptions {
  /** Name of the calling program (`X-Keepfold-Client`); the member's app profiles match on it. */
  clientName?: string;
  /** Milliseconds before a call is abandoned. Default 30000. */
  timeoutMs?: number;
  /**
   * A fetch to use instead of the global one, for a server whose certificate the system does not
   * trust (Node: a fetch built on an undici Agent with your CA). Or set NODE_EXTRA_CA_CERTS.
   */
  fetch?: typeof fetch;
}

const LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]", "::1"];
const MAX_BODY = 32 * 1024 * 1024;

export class KeepfoldError extends Error {
  readonly code: string;
  readonly status: number;
  constructor(code: string, message: string, status: number) {
    super(`${code} (${status}): ${message}`);
    this.name = "KeepfoldError";
    this.code = code;
    this.status = status;
  }
}

export class KeepfoldClient {
  readonly #base: string;
  readonly #token: string;
  readonly #opts: ClientOptions;

  constructor(baseUrl: string, token: string, options: ClientOptions = {}) {
    let url: URL;
    try {
      url = new URL(baseUrl);
    } catch {
      throw new TypeError("baseUrl is not a valid URL.");
    }
    const local = LOCAL_HOSTS.includes(url.hostname);
    if (!(url.protocol === "https:" || (url.protocol === "http:" && local))) {
      throw new TypeError("baseUrl must be https (http only for localhost, 127.0.0.1 or ::1).");
    }
    if (!token || !/^[\x21-\x7e]+$/.test(token)) {
      throw new TypeError("token is not a valid bearer token."); // never quotes the token
    }
    this.#base = baseUrl.replace(/\/+$/, "") + "/api/v1";
    this.#token = token;
    this.#opts = options;
  }

  toString(): string {
    return `KeepfoldClient(${this.#base})`;
  }
  toJSON(): string {
    return this.toString();
  }
  [Symbol.for("nodejs.util.inspect.custom")](): string {
    return this.toString();
  }

  /** Run a tool by name; returns its result object. */
  async call(tool: string, args: Record<string, unknown> = {}): Promise<Result> {
    const out = await this.#send("POST", `/tools/${encodeURIComponent(tool)}`, args);
    return out.result as Result;
  }

  async find(q: string, options: FindOptions = {}): Promise<Result> {
    const p = new URLSearchParams({ q });
    for (const [k, v] of Object.entries(options)) if (v !== undefined) p.set(k, String(v));
    const out = await this.#send("GET", `/find?${p}`);
    return out.result as Result;
  }

  /** A page by id or `@space/id`. */
  async read(ref: string): Promise<Result> {
    const path = ref.split("/").map(encodeURIComponent).join("/").replace(/^%40/, "@");
    const out = await this.#send("GET", `/pages/${path}`);
    return out.result as Result;
  }

  add(kind: string, title: string, more: Record<string, unknown> = {}): Promise<Result> {
    return this.call("keepfold_add", { ...more, kind, title });
  }

  log(kind: string, payload: Record<string, unknown>, more: Record<string, unknown> = {}): Promise<Result> {
    return this.call("keepfold_log", { ...more, kind, payload });
  }

  /** Your user id, role, and the spaces you may read and write. */
  async me(): Promise<Me> {
    return (await this.#send("GET", "/me")) as unknown as Me;
  }

  async #send(method: string, path: string, body?: Record<string, unknown>): Promise<Record<string, unknown>> {
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.#token}`,
      Accept: "application/json",
    };
    if (this.#opts.clientName) headers["X-Keepfold-Client"] = this.#opts.clientName;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res: Response;
    try {
      res = await (this.#opts.fetch ?? fetch)(this.#base + path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        redirect: "manual",
        signal: AbortSignal.timeout(this.#opts.timeoutMs ?? 30000),
      });
    } catch (e) {
      // the error's type only: a fetch error can quote the URL
      throw new KeepfoldError("connection_failed", `No answer from the server (${(e as Error)?.name ?? "Error"}).`, 0);
    }
    const text = await res.text();
    if (text.length > MAX_BODY) throw new KeepfoldError("bad_response", "The reply is too large.", res.status);
    let out: unknown;
    try {
      out = JSON.parse(text);
    } catch {
      out = undefined;
    }
    const isObj = typeof out === "object" && out !== null && !Array.isArray(out);
    if (res.status >= 300 || res.type === "opaqueredirect" || !isObj) {
      const err = isObj ? (out as { error?: { code?: unknown; message?: unknown } }).error : undefined;
      if (err && typeof err === "object") {
        throw new KeepfoldError(String(err.code ?? "error"), String(err.message ?? ""), res.status);
      }
      throw new KeepfoldError("bad_response", "The server sent no usable answer.", res.status);
    }
    return out as Record<string, unknown>;
  }
}
