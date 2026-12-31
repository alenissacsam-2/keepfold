// The team pages, member side (design B9). Every node is built with createElement, textContent
// and setAttribute: text from the server (names, titles, page text) is data and is never parsed as
// markup. No inline script, no outside request: only this server's /api/team and /auth routes.
// admin.js (loaded after this file) adds the admin sections through KF.add.
"use strict";

(function () {
  const KF = (window.KF = { csrf: "", role: "", me: null, sections: [], spaces: [], current: "", pending: 0 });
  const $ = (id) => document.getElementById(id);
  const PROPS = new Set(["value", "disabled", "hidden", "checked"]);
  let serial = 0;

  // ---- small builders -------------------------------------------------------------------------

  function el(tag, props, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "text") e.textContent = String(v);
      else if (k === "on") for (const [t, fn] of Object.entries(v)) e.addEventListener(t, fn);
      else if (PROPS.has(k)) e[k] = v;
      else e.setAttribute(k, String(v));
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) e.append(kid);
    return e;
  }

  const board = (title, note, ...kids) =>
    el("div", { class: "board" },
      el("div", { class: "band" }, el("h2", { text: title }), note ? el("span", { class: "band-note", text: note }) : null),
      ...kids);

  function row(title, subs, ...acts) {
    const ttl = typeof title === "string" ? el("span", { class: "ttl", text: title }) : el("span", { class: "ttl" }, title);
    return el("div", { class: "brow" },
      el("div", { class: "t" }, el("div", { class: "line1" }, ttl), ...(subs || []).map((s) => el("span", { class: "sub", text: s }))),
      el("div", { class: "acts" }, ...acts));
  }

  const empty = (t) => el("p", { class: "pad ink-2", text: t });

  function field(label, input) {
    const id = "f" + ++serial;
    input.setAttribute("id", id);
    return el("div", { class: "field" }, el("label", { for: id, text: label }), input);
  }

  // a label over a control, for the inline rows of buttons and fields
  function labelled(label, input) {
    const id = "f" + ++serial;
    input.setAttribute("id", id);
    return el("label", { for: id }, label, input);
  }

  function say(text, bad) {
    const m = $("msg");
    m.textContent = text || "";
    m.setAttribute("class", bad ? "foot bad" : "foot");
  }

  async function busy(b, fn) {
    b.setAttribute("aria-busy", "true");
    try {
      await fn();
    } finally {
      b.removeAttribute("aria-busy");
    }
  }

  function btn(label, fn, cls) {
    const b = el("button", { type: "button", class: "btn" + (cls ? " " + cls : ""), text: label });
    b.addEventListener("click", () => busy(b, fn));
    return b;
  }

  // a destructive button: the first click asks, a second one within 5 seconds does it
  // (no window.confirm: it blocks automation)
  function confirmBtn(label, confirmLabel, fn, cls) {
    let timer = null;
    const b = el("button", { type: "button", class: "btn" + (cls ? " " + cls : ""), text: label });
    b.addEventListener("click", async () => {
      if (timer === null) {
        b.textContent = confirmLabel;
        timer = setTimeout(() => {
          timer = null;
          b.textContent = label;
        }, 5000);
        return;
      }
      clearTimeout(timer);
      timer = null;
      b.textContent = label;
      await busy(b, fn);
    });
    return b;
  }

  const day = (t) => (t ? String(t).slice(0, 10) : "never");
  const clip = (s) => (s.length > 300 ? s.slice(0, 300) + "..." : s);
  const fieldsOf = (args) =>
    Object.entries(args || {}).map(([k, v]) => clip(k + ": " + (typeof v === "string" ? v : JSON.stringify(v))));

  // ---- talking to the server ------------------------------------------------------------------

  function rawFetch(method, path, body) {
    const opts = { method: method, credentials: "same-origin", headers: {} };
    if (method !== "GET") {
      opts.headers["Content-Type"] = "application/json";
      opts.headers["X-Keepfold-CSRF"] = KF.csrf;
      opts.body = JSON.stringify(body || {});
    }
    return fetch(path, opts);
  }

  async function api(method, path, body) {
    const r = await rawFetch(method, path, body);
    if (r.status === 401) window.location.assign("/login"); // the session ended: sign in again
    let data = {};
    try {
      data = await r.json();
    } catch (e) {
      data = {};
    }
    return { ok: r.ok, status: r.status, data: data };
  }

  const bad = (r) => say(r.data && r.data.message ? r.data.message : "That did not work.", true);

  async function download(path, body, name) {
    const r = await rawFetch("POST", path, body);
    if (r.status === 401) window.location.assign("/login");
    if (!r.ok) return say("That could not be downloaded.", true);
    const url = URL.createObjectURL(await r.blob());
    const a = el("a", { href: url, download: name });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    say("Downloaded " + name + ".");
  }

  Object.assign(KF, { el, board, row, empty, field, labelled, say, btn, confirmBtn, api, bad, day, download, fieldsOf });

  // ---- navigation -----------------------------------------------------------------------------

  KF.add = (group, id, title, render, when) => KF.sections.push({ group, id, title, render, when });

  const visible = (s) => (s.group === "admin" ? KF.role === "admin" : true) && (!s.when || s.when());

  function buildNav() {
    for (const s of KF.sections) {
      if (!visible(s)) continue;
      const b = el("button", { type: "button", "data-s": s.id, text: s.title });
      if (s.id === "queue") b.append(el("span", { class: "badge", id: "queue-badge", hidden: true }));
      b.addEventListener("click", () => go(s.id));
      $(s.group === "admin" ? "nav-admin" : "nav-you").append(b);
    }
    $("side-admin").hidden = $("nav-admin").hidden = KF.role !== "admin";
  }

  function setBadge(n) {
    KF.pending = Math.max(0, n);
    const b = $("queue-badge");
    if (b) {
      b.textContent = String(KF.pending);
      b.hidden = KF.pending === 0;
    }
  }

  function go(id) {
    if (window.location.hash !== "#" + id) window.location.hash = "#" + id;
    show(id);
  }

  async function show(id) {
    const s = KF.sections.find((x) => x.id === id && visible(x));
    if (!s || KF.current === id) return;
    KF.current = id;
    for (const b of document.querySelectorAll("button")) {
      if (b.getAttribute("data-s") === null) continue;
      if (b.getAttribute("data-s") === id) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    }
    $("title").textContent = s.title;
    const box = el("div");
    $("body").replaceChildren(box);
    say("");
    $("title").focus();
    try {
      await s.render(box);
    } catch (e) {
      box.replaceChildren(empty("This page could not be loaded."));
    }
  }

  const fromHash = () => (window.location.hash || "").replace(/^#/, "");

  // ---- the license banner and the header --------------------------------------------------------

  function banner(l) {
    const b = $("banner");
    let t = "";
    if (l.mode === "evaluation") t = "Evaluation: " + l.days_left + " days left, " + l.used + " of " + l.seats + " people";
    else if (l.mode === "licensed" && l.days_left <= 30) t = "Licensed to " + l.firm + " until " + l.until;
    else if (l.mode === "grace") t = "License ended: " + l.days_left + " days of grace left. Renew it.";
    else if (l.mode === "expired") t = "License expired: pages are read-only; exports still work";
    b.textContent = t;
    b.setAttribute("class", "readonly" + (l.mode === "expired" ? " expired" : ""));
    b.hidden = t === "";
  }

  // ---- the member sections ----------------------------------------------------------------------

  KF.add("you", "spaces", "Spaces", async (box) => {
    const rows = [row("Your own space", ["Only you can read it."])];
    for (const s of KF.spaces) rows.push(row(s.name, ["@" + s.id], el("span", { class: "count", text: s.perm })));
    box.append(board("Spaces", String(KF.spaces.length) + " shared", ...rows));
    if (KF.spaces.length === 0) box.append(empty("You are not in a shared space yet."));
  });

  KF.add("you", "search", "Search", async (box) => {
    const out = el("div");
    const q = el("input", { type: "text", autocomplete: "off" });
    const form = el("form", { class: "formrow" }, labelled("Search", q), el("button", { type: "submit", class: "btn lit", text: "Search" }));
    let results = null;

    async function open(ref) {
      const r = await api("GET", "/api/team/read?ref=" + encodeURIComponent(ref));
      if (!r.ok) return bad(r);
      // page text is untrusted: plain text only (textContent, pre-wrap), never links or images
      // who wrote each line (shared pages only): a plain table, text nodes only
      const who = Array.isArray(r.data.attribution) && r.data.attribution.length
        ? el("table", { class: "attribution" },
          el("tr", {}, ...["Line", "Proposed by", "Approved by", "Day"].map((h) => el("th", { text: h }))),
          ...r.data.attribution.map((a) => el("tr", {}, el("td", { text: a.line }),
            el("td", { text: a.proposer || "unknown" }), el("td", { text: a.approver || "" }), el("td", { text: a.day || "" }))))
        : null;
      out.replaceChildren(
        board(String(r.data.title), r.data.space ? "@" + r.data.space : "your own", el("div", { class: "pagetext", text: String(r.data.text) }), who),
        el("div", { class: "pad" }, btn("Back to results", async () => out.replaceChildren(results))));
    }

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const term = q.value.trim();
      if (!term) return;
      const r = await api("GET", "/api/team/search?q=" + encodeURIComponent(term));
      if (!r.ok) return bad(r);
      const hits = r.data.results;
      results = board("Results", String(hits.length), ...(hits.length ? hits.map((h) =>
        row(el("button", { type: "button", class: "linkbtn", text: h.title || h.id, on: { click: () => open(h.id) } }),
          [(h.space ? "@" + h.space : "your own") + (h.snippet ? ": " + h.snippet : "")])) : [empty("Nothing found.")]));
      out.replaceChildren(results);
    });
    box.append(board("Search your spaces", null, form), out);
  });

  KF.add("you", "proposals", "My proposals", async (box) => {
    const r = await api("GET", "/api/team/queue/mine");
    const items = r.ok ? r.data.items : [];
    box.append(board("Waiting for a steward", String(items.length), ...(items.length ? items.map((it) =>
      row(kindOf(it.tool), ["In @" + it.space, ...fieldsOf(it.args)], el("span", { class: "ink-2", text: "Waiting" }))) : [empty("No proposals waiting.")])));
  });

  const kindOf = (tool) => (tool === "keepfold_add" ? "New page" : "Change to a page");

  KF.add("you", "queue", "Queue", async (box) => {
    const mine = KF.spaces.filter((s) => s.perm === "steward");
    let total = 0;
    for (const sp of mine) {
      const r = await api("GET", "/api/team/queue?space=" + encodeURIComponent(sp.id));
      const items = r.ok ? r.data.items : [];
      total += items.length;
      box.append(board(sp.name, items.length + " waiting", ...items.map((it) => queueRow(it, sp))));
    }
    setBadge(total);
    if (total === 0) box.append(empty("No proposals waiting."));
  }, () => KF.spaces.some((s) => s.perm === "steward"));

  function queueRow(it, sp) {
    const acts = el("div", { class: "acts" });
    const t = el("div", { class: "t" },
      el("div", { class: "line1" }, el("span", { class: "ttl", text: it.who }), el("span", { class: "val", text: kindOf(it.tool) })),
      ...fieldsOf(it.args).map((f) => el("span", { class: "sub", text: f })),
      ...(it.decisions || []).map((d) => el("span", { class: "sub", text: "Decision: " + clip(d.title) + " (" + [d.date, d.status].filter(Boolean).join(", ") + ")" })));
    const rowEl = el("div", { class: "brow" }, t, acts);
    const inputs = {};
    let editor = null;

    const edits = () => {
      if (!editor) return null;
      const a = it.args, v = (k) => inputs[k].value;
      if (it.tool === "keepfold_patch") return { target: v("target"), text: v("text") };
      const out = { title: v("title") };
      if (v("raw_text") !== (a.raw_text || "")) out.raw_text = v("raw_text");
      if (v("summary") !== ((a.fields || {}).summary || "")) out.fields = { ...(a.fields || {}), summary: v("summary") };
      return out;
    };

    const buildEditor = () => {
      const a = it.args, mk = (k, label, val, area) => {
        inputs[k] = el(area ? "textarea" : "input", { type: area ? null : "text", value: val });
        return labelled(label, inputs[k]);
      };
      return it.tool === "keepfold_patch"
        ? el("div", { class: "edit" }, mk("target", "Section", a.target || ""), mk("text", "Text", a.text || "", true))
        : el("div", { class: "edit" }, mk("title", "Title", a.title || ""), mk("summary", "Summary", (a.fields || {}).summary || ""),
          mk("raw_text", "Body", a.raw_text || "", true));
    };

    const approve = btn("Approve", async () => {
      const r = await api("POST", "/api/team/queue/approve", { space: it.space, id: it.id, edits: edits() });
      if (!r.ok) return bad(r);
      setBadge(KF.pending - 1);
      say("Approved.");
      acts.replaceChildren(el("span", { class: "saved", text: "Approved" }), btn("Undo", async () => {
        const u = await api("POST", "/api/team/queue/undo", { space: it.space, id: it.id });
        if (!u.ok) return bad(u);
        say("Undone.");
        acts.replaceChildren(el("span", { class: "ink-2", text: "Undone" }));
      }));
    }, "lit");
    const edit = btn("Edit", async () => {
      if (editor) {
        editor.remove();
        editor = null;
      } else {
        editor = buildEditor();
        t.append(editor);
      }
    });
    const reject = confirmBtn("Reject", "Confirm reject", async () => {
      const r = await api("POST", "/api/team/queue/reject", { space: it.space, id: it.id });
      if (!r.ok) return bad(r);
      setBadge(KF.pending - 1);
      say("Rejected.");
      rowEl.remove();
    });
    acts.append(approve, edit, reject);
    return rowEl;
  }

  KF.add("you", "receipts", "Receipts", async (box) => {
    if (KF.spaces.length === 0) return box.append(empty("You are not in a shared space yet."));
    const sel = el("select", {}, ...KF.spaces.map((s) => el("option", { value: s.id, text: s.name })));
    const list = el("div");
    const load = async () => {
      const r = await api("GET", "/api/team/receipts?space=" + encodeURIComponent(sel.value));
      const rs = r.ok ? r.data.receipts : [];
      list.replaceChildren(board("Last 30 days", String(rs.length), ...(rs.length ? rs.map((x) =>
        row(x.text, [x.day + " " + x.time, ...x.lines], x.undone ? el("span", { class: "ink-2", text: "Undone" }) : null)) : [empty("No receipts yet.")])));
    };
    sel.addEventListener("change", load);
    box.append(board("What was saved to a space", null, el("div", { class: "formrow" }, labelled("Space", sel))), list);
    await load();
  });

  KF.add("you", "tokens", "Apps and tokens", async (box) => {
    const label = el("input", { type: "text", value: "laptop", maxlength: "40" });
    const days = el("input", { type: "number", value: "90", min: "1", max: "366" });
    const code = el("div");
    const list = el("div");

    const load = async () => {
      const r = await api("GET", "/api/team/tokens");
      const ts = r.ok ? r.data.tokens : [];
      list.replaceChildren(board("Your tokens", String(ts.length), ...(ts.length ? ts.map((t) =>
        row(t.label, ["Created " + day(t.created_at), "Expires " + day(t.expires_at), "Last used " + day(t.last_used_at)],
          t.state === "revoked" ? el("span", { class: "ink-2", text: "Revoked" }) :
            confirmBtn("Revoke", "Confirm revoke", async () => {
              const x = await api("POST", "/api/team/tokens/revoke", { id: t.id });
              if (!x.ok) return bad(x);
              say("Token revoked.");
              await load();
            }))) : [empty("No tokens yet.")])));
    };

    const create = btn("Create token", async () => {
      const r = await api("POST", "/api/team/tokens", { label: label.value.trim(), days: Number(days.value) });
      if (!r.ok) return bad(r);
      say("Token created.");
      code.replaceChildren(el("div", { class: "pad" },
        el("p", { text: "Shown once. On your computer run: keepfold business join" }),
        el("div", { class: "joincode", id: "joincode", text: r.data.code }),
        btn("Copy", async () => {
          try {
            await navigator.clipboard.writeText(r.data.code);
            say("Copied.");
          } catch (e) {
            say("Select the code and copy it.", true);
          }
        })));
      await load();
    }, "lit");
    box.append(board("Connect an AI app", null, el("div", { class: "formrow" }, labelled("Label", label), labelled("Valid for (days)", days), create), code), list);
    await load();
  });

  KF.add("you", "export", "My export", async (box) => {
    const mine = KF.spaces.filter((s) => s.perm === "steward");
    box.append(board("Export", null,
      row("Your own space", ["Everything in your own space, as a zip."], btn("Download", () => download("/api/team/export", {}, "keepfold-me.zip"))),
      ...mine.map((s) => row(s.name, ["The whole space, as a zip."], btn("Export", () => download("/api/team/export", { space: s.id }, "keepfold-" + s.id + ".zip"))))));
  });

  // ---- start ------------------------------------------------------------------------------------

  async function boot() {
    const s = await api("GET", "/auth/session");
    if (!s.ok) return;
    KF.csrf = s.data.csrf;
    KF.role = s.data.role;
    const [me, sp] = await Promise.all([api("GET", "/api/team/me"), api("GET", "/api/team/spaces")]);
    if (me.ok) {
      KF.me = me.data;
      $("who").textContent = (me.data.name || me.data.email) + ", " + me.data.role;
      banner(me.data.license);
    }
    KF.spaces = sp.ok ? sp.data.spaces : [];
    buildNav();
    let waiting = 0; // the Queue's badge counts what waits in every space the member stewards
    for (const x of KF.spaces.filter((y) => y.perm === "steward")) {
      const q = await api("GET", "/api/team/queue?space=" + encodeURIComponent(x.id));
      if (q.ok) waiting += q.data.items.length;
    }
    setBadge(waiting);
    $("signout").addEventListener("click", async () => {
      await api("POST", "/auth/logout", {});
      window.location.assign("/login");
    });
    window.addEventListener("hashchange", () => show(fromHash()));
    await show(KF.sections.some((x) => x.id === fromHash() && visible(x)) ? fromHash() : "spaces");
  }

  KF.boot = boot;
  // the deferred scripts (this one and admin.js) have all run by DOMContentLoaded
  document.addEventListener("DOMContentLoaded", boot);
})();
