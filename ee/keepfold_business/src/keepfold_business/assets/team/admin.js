// The team pages, admin side (design B9). Loaded after team.js and always loaded: the sections
// only appear in the nav when /auth/session says the role is admin, and the server checks the role
// on every /api/team/admin route anyway. Names, emails, counts, dates and hashed ids only; never
// page text. Same rule as team.js: nodes are built with createElement and textContent.
"use strict";

(function () {
  const KF = window.KF;
  if (!KF) return;
  const { el, board, row, empty, labelled, field, say, btn, confirmBtn, api, bad, day, download } = KF;
  const A = "/api/team/admin/";

  const th = (...names) => el("thead", {}, el("tr", {}, ...names.map((n) => el("th", { scope: "col", text: n }))));
  const td = (...kids) => el("td", {}, ...kids);
  const table = (head, ...rows) => el("div", { class: "table-scroll" }, el("table", {}, th(...head), el("tbody", {}, ...rows)));
  const opts = (values) => values.map((v) => el("option", { value: v, text: v }));

  // run a POST, say what happened, then reload the page's data
  async function post(path, body, ok, reload) {
    const r = await api("POST", A + path, body);
    if (!r.ok) {
      bad(r);
      return r;
    }
    say(ok);
    if (reload) await reload();
    return r;
  }

  // ---- people -----------------------------------------------------------------------------------

  KF.add("admin", "people", "People", async (box) => {
    const list = el("div");
    const shown = el("div");

    // a sign-in link from the server, shown once with a Copy button
    function showLink(who, link) {
      if (typeof link !== "string" || !link.startsWith("/auth/invite#")) return shown.replaceChildren();
      const url = window.location.origin + link;
      shown.replaceChildren(board("Sign-in link for " + who, null, el("div", { class: "pad" },
        el("p", { text: "Send this link to them. Works once, for 72 hours." }),
        el("div", { class: "joincode", id: "signinlink", text: url }),
        btn("Copy", async () => {
          try {
            await navigator.clipboard.writeText(url);
            say("Copied.");
          } catch (e) {
            say("Select the link and copy it.", true);
          }
        }))));
    }

    async function newLink(u, load) {
      const r = await post("users/link", { id: u.id }, "New sign-in link made.", load);
      if (r.ok) showLink(u.email, r.data.link);
    }
    const email = el("input", { type: "text", autocomplete: "off" });
    const name = el("input", { type: "text", autocomplete: "off" });
    const role = el("select", {}, ...opts(["member", "viewer", "admin"]));

    function person(u, roles, load) {
      const me = KF.me && KF.me.id === u.id;
      const sel = el("select", { "aria-label": "Role of " + u.email, disabled: me }, ...opts(roles));
      sel.value = u.role;
      sel.addEventListener("change", async () => {
        const r = await post("users/role", { id: u.id, role: sel.value }, "Role changed.", load);
        if (!r.ok) sel.value = u.role;
      });
      const acts = [];
      if (!me && u.status !== "disabled") acts.push(btn("Disable", () => post("users/status", { id: u.id, status: "disabled" }, "Disabled.", load)));
      if (!me && u.status === "disabled") acts.push(btn("Enable", () => post("users/status", { id: u.id, status: "active" }, "Enabled.", load)));
      if (!me && u.link && u.status === "invited") acts.push(btn("New sign-in link", () => newLink(u, load)));
      if (!me && u.link && u.status === "active") acts.push(confirmBtn("New sign-in link", "Confirm reset", () => newLink(u, load)));
      if (!me && u.status === "disabled") {
        const typed = el("input", { type: "text", autocomplete: "off", "aria-label": "Type " + u.email + " to remove them" });
        const remove = btn("Remove", () => post("users/remove", { id: u.id, email: typed.value }, "Removed.", load), "danger");
        remove.disabled = true;
        typed.addEventListener("input", () => {
          remove.disabled = typed.value.trim().toLowerCase() !== u.email;
        });
        acts.push(typed, remove);
      }
      return el("tr", {}, td(u.name || "-"), td(u.email), td(sel), td(u.status), td(String(u.tokens)), td(el("div", { class: "cell-acts" }, ...acts)));
    }

    async function load() {
      const r = await api("GET", A + "users");
      if (!r.ok) return list.replaceChildren(empty("Could not load people."));
      list.replaceChildren(board("People", String(r.data.users.length), table(
        ["Name", "Email", "Role", "Status", "Tokens", "Actions"], ...r.data.users.map((u) => person(u, r.data.roles, load)))));
    }

    const add = btn("Add person", async () => {
      const who = email.value.trim();
      const r = await post("users", { email: email.value, name: name.value, role: role.value }, "Person added.", load);
      if (!r.ok) return;
      email.value = name.value = "";
      showLink(who, r.data.link);
    }, "lit");
    box.append(board("Add a person", null, el("div", { class: "formrow" }, labelled("Email", email), labelled("Name", name), labelled("Role", role), add)), shown, list,
      el("p", { class: "pad ink-2", text: "New sign-in link is for someone who lost their phone or password. It turns off their password and authenticator and signs them out. Their AI app tokens keep working; revoke those under Tokens and kill switch." }));
    await load();
  });

  // ---- spaces and access --------------------------------------------------------------------------

  KF.add("admin", "access", "Spaces and access", async (box) => {
    const list = el("div");
    const sid = el("input", { type: "text", autocomplete: "off" });
    const sname = el("input", { type: "text", autocomplete: "off" });

    function spaceBoard(sp, d, load) {
      const who = el("select", {}, el("option", { value: "*", text: "Everyone" }), ...d.people.map((p) => el("option", { value: p.id, text: p.name })));
      const perm = el("select", {}, ...opts(d.perms));
      const days = el("input", { type: "number", min: "1", max: "3650", value: sp.retention_days === null ? "" : String(sp.retention_days) });
      const save = (value) => post("spaces/retention", { id: sp.id, days: value }, "Retention saved.", load);
      const grants = sp.grants.map((g) => el("tr", {}, td(g.who), td(g.perm),
        td(btn("Remove", () => post("grants/remove", { space: sp.id, user: g.user }, "Access removed.", load)))));
      return board(sp.name, "@" + sp.id,
        sp.grants.length ? table(["Person", "Access", "Action"], ...grants) : empty("Nobody has access yet."),
        el("div", { class: "formrow" }, labelled("Person", who), labelled("Access", perm),
          btn("Add", () => post("grants", { space: sp.id, user: who.value, perm: perm.value }, "Access added.", load))),
        el("div", { class: "formrow" }, labelled("Delete pages after (days; empty keeps them)", days),
          btn("Save", () => save(days.value === "" ? null : Number(days.value))),
          btn("Keep forever", () => save(null))));
    }

    async function load() {
      const r = await api("GET", A + "spaces");
      if (!r.ok) return list.replaceChildren(empty("Could not load spaces."));
      list.replaceChildren(...(r.data.spaces.length ? r.data.spaces.map((s) => spaceBoard(s, r.data, load)) : [empty("No spaces yet.")]));
    }

    const create = btn("Create space", async () => {
      const r = await post("spaces", { id: sid.value, name: sname.value }, "Space created.", load);
      if (r.ok) sid.value = sname.value = "";
    }, "lit");
    box.append(board("Create a space", null, el("div", { class: "formrow" },
      labelled("Id (lowercase letters, digits, - and .)", sid), labelled("Name", sname), create)), list);
    await load();
  });

  // ---- tokens and the kill switch -----------------------------------------------------------------

  KF.add("admin", "killswitch", "Tokens and kill switch", async (box) => {
    const list = el("div");
    const typed = el("input", { type: "text", autocomplete: "off" });
    const stop = btn("Stop every AI app now", async () => {
      const r = await api("POST", A + "kill", { confirm: typed.value });
      if (!r.ok) return bad(r);
      window.location.assign("/login"); // every web session ended, this one too
    }, "danger");
    stop.disabled = true;
    typed.addEventListener("input", () => {
      stop.disabled = typed.value !== "STOP";
    });
    const zone = board("Danger zone", null,
      el("p", { class: "pad", text: "Every app's token is refused until you resume, and everyone is signed out of these pages, you too. People can sign in here again; their AI apps stay stopped." }),
      el("div", { class: "formrow" }, labelled("Type STOP to confirm", typed), stop));
    zone.setAttribute("class", "board danger");

    async function load() {
      const r = await api("GET", A + "tokens");
      if (!r.ok) return list.replaceChildren(empty("Could not load tokens."));
      const resume = r.data.killed ? board("AI apps are stopped", null,
        row("Every token is refused.", ["Resume to let the apps in again."],
          btn("Resume access", () => post("kill", { off: true }, "Access resumed.", load)))) : null;
      list.replaceChildren(resume, board("All tokens", String(r.data.tokens.length), r.data.tokens.length ? table(
        ["Person", "Label", "Last used", "State", "Action"], ...r.data.tokens.map((t) => el("tr", {}, td(t.who), td(t.label), td(day(t.last_used_at)), td(t.state),
          td(t.state === "live" ? confirmBtn("Revoke", "Confirm revoke", () => post("tokens/revoke", { id: t.id }, "Token revoked.", load)) : "")))) : empty("No tokens yet.")));
    }
    box.append(list, zone);
    await load();
  });

  // ---- audit ------------------------------------------------------------------------------------

  KF.add("admin", "audit", "Audit", async (box) => {
    const f = {};
    const mk = (k, label) => labelled(label, (f[k] = el("input", { type: "text", autocomplete: "off" })));
    const list = el("div");
    const verdict = el("p", { class: "pad ink-2" });
    const filters = () => ({ actor: f.actor.value, hid: f.hid.value, action: f.action.value, from: f.from.value, to: f.to.value });

    async function load() {
      const qs = Object.entries(filters()).filter(([, v]) => v.trim()).map(([k, v]) => k + "=" + encodeURIComponent(v.trim())).join("&");
      const r = await api("GET", A + "audit" + (qs ? "?" + qs : ""));
      if (!r.ok) return list.replaceChildren(empty("Could not load the audit."));
      list.replaceChildren(board("Records", String(r.data.rows.length), r.data.rows.length ? table(
        ["Time", "Action", "Person", "Space", "Pages (hashed)", "Result"], ...r.data.rows.map((x) =>
          el("tr", {}, td(x.ts), td(x.action), td(x.actor), td(x.space || "-"), el("td", { class: "wrap mono", text: x.ids.join(" ") || "-" }), td(x.result)))) :
        empty("No records match.")));
    }

    const verify = btn("Verify chain", async () => {
      const r = await api("GET", A + "audit/verify");
      if (!r.ok) return bad(r);
      const t = r.data.ok ? "Chain OK: " + r.data.records + " records." : "Chain broken at record " + r.data.broken.seq + ".";
      verdict.textContent = t;
      say(t, !r.data.ok);
    });
    const exp = btn("Export", () => download(A + "audit/export", { from: f.from.value.trim(), to: f.to.value.trim() }, "keepfold-audit.jsonl"));
    box.append(board("Filter", null, el("div", { class: "formrow" },
      mk("actor", "Person (user id)"), mk("hid", "Page hash"), mk("action", "Action"), mk("from", "From (YYYY-MM-DD)"), mk("to", "To (YYYY-MM-DD)"),
      btn("Apply", load, "lit"), verify, exp), verdict), list);
    await load();
  });

  // ---- exports ----------------------------------------------------------------------------------

  KF.add("admin", "exports", "Exports", async (box) => {
    const [sp, ex] = await Promise.all([api("GET", A + "spaces"), api("GET", A + "exports")]);
    const spaces = sp.ok ? sp.data.spaces : [];
    const files = ex.ok ? ex.data.exports : [];
    box.append(
      board("Export a space", "stewards see that you did", ...(spaces.length ? spaces.map((s) =>
        row(s.name, ["@" + s.id], btn("Export", () => download("/api/team/export", { space: s.id }, "keepfold-" + s.id + ".zip")))) : [empty("No spaces yet.")])),
      board("Exports on the server", "removed after 7 days", files.length ? table(["Name", "Size", "Made"], ...files.map((x) =>
        el("tr", {}, el("td", { class: "wrap", text: x.name }), td(x.bytes + " bytes"), td(x.made)))) : empty("No exports on the server.")));
  });

  // ---- forget -----------------------------------------------------------------------------------

  KF.add("admin", "forget", "Forget", async (box) => {
    const ref = el("input", { type: "text", autocomplete: "off" });
    const why = el("select", {}, ...[["asked", "Person asked"], ["legal", "Legal or HR request"], ["mistake", "Saved by mistake"], ["retention", "Past its keep date"], ["other", "Other"]].map(([v, t]) => el("option", { value: v, text: t })));
    const result = el("div");
    const go = confirmBtn("Forget everywhere", "Confirm forget", async () => {
      const r = await api("POST", A + "forget", { ref: ref.value, reason: why.value });
      if (!r.ok) return bad(r);
      say("Forgotten.");
      const counts = Object.entries(r.data.removed).map(([k, v]) => k + ": " + v);
      result.replaceChildren(board("Receipt", r.data.vaults.length + " places", row("Removed from", r.data.vaults),
        row("Counts", counts.length ? counts : ["nothing counted"]), ...(r.data.left.length ? [row("Still held", r.data.left)] : [])));
    }, "danger");
    box.append(board("Forget a page", "cannot be undone", el("p", { class: "pad", text: "Removes one page, its events and its caches from every space and every removed person's space. Write @space/page-id to limit it to one space." }),
      el("div", { class: "formrow" }, labelled("Page", ref), labelled("Reason", why), go)), result);
  });

  // ---- license ----------------------------------------------------------------------------------

  KF.add("admin", "license", "License", async (box) => {
    const key = el("textarea", { rows: "4", spellcheck: "false" });
    const list = el("div");
    async function load() {
      const r = await api("GET", A + "license");
      if (!r.ok) return list.replaceChildren(empty("Could not load the license."));
      const s = r.data;
      list.replaceChildren(board("License", s.mode, row("State", [s.mode]), row("Firm", [s.firm || "none"]),
        row("People", [s.used + " of " + s.seats]), row("Days left", [String(s.days_left)]), ...(s.why ? [row("Note", [s.why])] : [])));
    }
    const install = btn("Install", async () => {
      const r = await post("license", { key: key.value }, "License installed.", load);
      if (r.ok) key.value = "";
    }, "lit");
    box.append(list, board("Install a key", null, field("License key", key), el("div", { class: "formrow" }, install)));
    await load();
  });

  // ---- settings (read only) -----------------------------------------------------------------------

  KF.add("admin", "settings", "Settings", async (box) => {
    const r = await api("GET", A + "settings");
    if (!r.ok) return box.append(empty("Could not load the settings."));
    const s = r.data;
    const disk = { on: "Encrypted", off: "Not encrypted", unknown: "Could not tell" }[s.disk.state] || s.disk.state;
    box.append(board("Settings", "read only",
      row("TLS", [s.tls.mode === "generated" ? "Generated certificate" : "Your own certificate files", "Fingerprint: " + (s.tls.fingerprint || "none")]),
      row("Disk encryption", [disk + (s.disk.method ? ": " + s.disk.method : "")]),
      row("Zero egress", [s.zero_egress ? "On: no outside connections" : "Off"]),
      row("Sign-in providers", s.oidc.length ? s.oidc.map((o) => o.name + " (" + o.issuer + ")") : ["None: password and authenticator code"])));
  });

  // ---- status (read only) -------------------------------------------------------------------------

  const size = (n) => (n >= 1073741824 ? (n / 1073741824).toFixed(1) + " GB" : n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : n + " bytes");

  KF.add("admin", "status", "Status", async (box) => {
    const r = await api("GET", A + "status");
    if (!r.ok) return box.append(empty("Could not load the status."));
    const s = r.data;
    const b = s.backup;
    const rows = [
      ["Last backup", b.made ? b.made + (b.bytes === null ? "" : ", " + size(b.bytes)) : "None"],
      ["Audit chain", s.audit.ok ? "Verifies, " + s.audit.records + " records, head " + (s.audit.head === null ? "none" : s.audit.head) : "Broken: " + s.audit.why],
      ["Disk free", size(s.disk.free) + " of " + size(s.disk.total)],
      ["People and spaces", s.counts.users + " people, " + s.counts.spaces + " spaces"],
      ...s.egress_exceptions.map((x) => ["Zero egress", "On, except: " + x.host + " (connector " + x.connector + ")"]),
      ["Stores", "Team database " + s.store.team_db + "; " + s.store.indexed + " of " + s.store.vaults + " spaces have a search index"],
    ];
    box.append(board("Status", "read only", table(["Check", "Result"], ...rows.map(([k, v]) => el("tr", {}, el("td", { text: k }), el("td", { class: "wrap", text: v }))))));
  });
})();
