// The sign-in and first-admin page. Text from the server is only ever set as text (textContent),
// never parsed as HTML; the page has no inline script, so CSP `default-src 'self'` holds.
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);

  function say(text) {
    $("msg").textContent = text;
  }

  async function post(url, body, csrf) {
    const headers = { "Content-Type": "application/json" };
    if (csrf) {
      headers["X-Keepfold-CSRF"] = csrf;
    }
    const r = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: headers,
      body: JSON.stringify(body),
    });
    let data = {};
    try {
      data = await r.json();
    } catch (e) {
      data = {};
    }
    return { ok: r.ok, status: r.status, data: data };
  }

  function field(form, name) {
    return form.elements.namedItem(name).value;
  }

  // the AI app consent view to come back to after signing in (the server checks it again)
  function nextPage() {
    const n = new URLSearchParams(window.location.search).get("next") || "";
    return /^\/oauth\/consent\?id=[A-Za-z0-9_-]{16,128}$/.test(n) ? n : "";
  }

  // where an AI app asked to be sent back; never a script or data URL
  function appPath(u) {
    try {
      const p = new URL(u).protocol;
      return !["javascript:", "data:", "vbscript:", "file:", "blob:", "about:"].includes(p);
    } catch (e) {
      return false;
    }
  }

  async function consent() {
    const id = new URLSearchParams(window.location.search).get("id") || "";
    $("signin").hidden = true;
    let r;
    try {
      r = await fetch("/oauth/pending?id=" + encodeURIComponent(id), { credentials: "same-origin" });
    } catch (e) {
      say("The team server cannot be reached.");
      return;
    }
    if (r.status === 401) {
      window.location.assign("/login?next=" + encodeURIComponent("/oauth/consent?id=" + id));
      return;
    }
    if (!r.ok) {
      say("This sign-in request is used, expired or wrong. Start again from your AI app.");
      return;
    }
    const d = await r.json();
    $("c-app").textContent = String(d.client || "An AI app");
    $("c-to").textContent = String(d.to || "");
    if (d.warning) {
      $("c-local").textContent = String(d.warning);
      $("c-local").hidden = false;
    }
    $("consent").hidden = false;
    const answer = async (allow) => {
      $("c-allow").disabled = $("c-deny").disabled = true;
      const s = await post("/oauth/approve", { id: id, allow: allow }, String(d.csrf || ""));
      const to = String(s.data.redirect || "");
      if (s.ok && appPath(to)) {
        say(allow ? "Done. You can go back to your AI app." : "Denied.");
        window.location.assign(to);
        return;
      }
      say("This sign-in request is used, expired or wrong. Start again from your AI app.");
    };
    $("c-allow").addEventListener("click", () => answer(true));
    $("c-deny").addEventListener("click", () => answer(false));
  }

  function localPath(p) {
    return typeof p === "string" && p.startsWith("/") && !p.startsWith("//") ? p : "/login";
  }

  async function signIn(ev) {
    ev.preventDefault();
    const f = ev.target;
    say("Signing in...");
    const r = await post("/auth/login", {
      email: field(f, "email"),
      password: field(f, "password"),
      code: field(f, "code"),
      next: nextPage(),
    });
    if (r.ok) {
      window.location.assign(localPath(r.data.next));
      return;
    }
    f.elements.namedItem("code").value = "";
    say(r.status === 429 ? "Too many attempts. Wait a few minutes." : "Sign-in failed.");
  }

  async function providers() {
    let list = [];
    try {
      const r = await fetch("/auth/providers", { credentials: "same-origin" });
      list = r.ok ? await r.json() : [];
    } catch (e) {
      list = [];
    }
    const ul = $("providers");
    for (const p of list) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.textContent = String(p.name);
      const back = nextPage();
      const start = p.kind === "saml" ? "/auth/saml/start?p=" : "/auth/oidc/start?p=";
      a.setAttribute("href", start + encodeURIComponent(String(p.id)) +
        (back ? "&next=" + encodeURIComponent(back) : ""));
      li.appendChild(a);
      ul.appendChild(li);
    }
    $("sso").hidden = list.length === 0;
  }

  async function bootstrap(ev, code) {
    ev.preventDefault();
    const f = ev.target;
    say("Setting up...");
    const r = await post("/auth/bootstrap", {
      code: code,
      email: field(f, "email"),
      name: field(f, "name"),
      password: field(f, "password"),
    });
    if (!r.ok) {
      say(String(r.data.error || "Setup failed."));
      return;
    }
    f.hidden = true;
    say("The admin account is ready.");
    $("secret").textContent = String(r.data.totp_secret || "");
    const link = String(r.data.otpauth || "");
    if (link.startsWith("otpauth://")) {
      $("otpauth").setAttribute("href", link);
    }
    $("totp").hidden = false;
  }

  async function invite(ev, code) {
    ev.preventDefault();
    const f = ev.target;
    say("Setting up...");
    const r = await post("/auth/invite", { code: code, password: field(f, "password") });
    if (!r.ok) {
      say(r.status === 429 ? "Too many attempts. Wait a few minutes." : String(r.data.error || "Setup failed."));
      return;
    }
    f.hidden = true;
    say("Your password is set.");
    $("i-secret").textContent = String(r.data.totp_secret || "");
    const link = String(r.data.otpauth || "");
    if (link.startsWith("otpauth://")) {
      $("i-otpauth").setAttribute("href", link);
    }
    $("i-totp").hidden = false;
  }

  function main() {
    if (window.location.pathname === "/oauth/consent") {
      consent();
      return;
    }
    if (window.location.pathname === "/auth/invite") {
      const code = window.location.hash.slice(1);
      // keep the code out of the address bar and history once read
      window.history.replaceState(null, "", "/auth/invite");
      $("signin").hidden = true;
      $("invite").hidden = false;
      $("inv").addEventListener("submit", (ev) => invite(ev, code));
      if (!code) {
        say("This sign-in link has no code. Use the full link your admin sent.");
      }
      return;
    }
    if (window.location.pathname === "/auth/bootstrap") {
      const code = window.location.hash.slice(1);
      // keep the code out of the address bar and history once read
      window.history.replaceState(null, "", "/auth/bootstrap");
      $("signin").hidden = true;
      $("bootstrap").hidden = false;
      $("boot").addEventListener("submit", (ev) => bootstrap(ev, code));
      if (!code) {
        say("This setup link has no code. Use the full link `keepfold business init` printed.");
      }
      return;
    }
    $("local").addEventListener("submit", signIn);
    providers();
  }

  main();
})();
