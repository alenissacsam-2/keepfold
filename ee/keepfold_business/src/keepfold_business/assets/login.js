// The sign-in and first-admin page. Text from the server is only ever set as text (textContent),
// never parsed as HTML; the page has no inline script, so CSP `default-src 'self'` holds.
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);

  function say(text) {
    $("msg").textContent = text;
  }

  async function post(url, body) {
    const r = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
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
      a.setAttribute("href", "/auth/oidc/start?p=" + encodeURIComponent(String(p.id)));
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
