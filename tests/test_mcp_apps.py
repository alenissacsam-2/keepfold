# ruff: noqa: E501
"""MCP Apps: the read-only recall card (ui://keepfold/recall.html) bound to keepfold_recall."""

import json
from pathlib import Path

import anyio
import pytest
from _web_shell_helpers import ev, run_page, until
from conftest import run
from mcp import Client
from mcp.client.extension import advertise

from keepfold.mcp_resources import CARD_URI
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
HTML = Path(__file__).resolve().parents[1] / "src" / "keepfold" / "assets" / "recall_card.html"
MIME = "text/html;profile=mcp-app"
APPS = advertise("io.modelcontextprotocol/ui", {"mimeTypes": [MIME]})


def test_resource_listed_and_read(root):
    async def main():
        async with Client(build_server(Vault(root))) as client:
            res = (await client.list_resources()).resources
            card = next(r for r in res if str(r.uri) == CARD_URI)
            assert card.mime_type == MIME and not (card.meta or {}).get("ui", {}).get("csp")
            got = (await client.read_resource(CARD_URI)).contents[0]
            assert got.mime_type == MIME and got.text == HTML.read_text(encoding="utf-8")

    anyio.run(main)


def test_only_recall_is_bound_and_the_extension_is_advertised(root):
    async def main():
        async with Client(build_server(Vault(root))) as client:
            assert "io.modelcontextprotocol/ui" in (client.server_capabilities.extensions or {})
            tools = (await client.list_tools()).tools
            assert len(tools) == 10  # the student set, the default
            bound = {t.name: t.meta for t in tools if (t.meta or {}).get("ui")}
            assert bound == {"keepfold_recall": {"ui": {"resourceUri": CARD_URI}}}

    anyio.run(main)


def test_recall_output_is_identical_with_and_without_the_card(root, monkeypatch):
    from keepfold import mcp_resources

    async def recall(server, **kw):
        async with Client(server, **kw) as client:
            return (
                await client.call_tool("keepfold_recall", {"query": "two pointers"})
            ).model_dump_json(by_alias=True)

    async def main():
        plain = await recall(build_server(Vault(root)))
        apps = await recall(build_server(Vault(root)), extensions=[APPS])
        monkeypatch.setattr(mcp_resources, "CARD_META", None)  # a server that never binds the card
        unbound = await recall(build_server(Vault(root)))
        assert '"two-pointers"' in plain and plain == apps == unbound

    anyio.run(main)


def test_html_is_self_contained_and_never_writes_markup():
    html = HTML.read_text(encoding="utf-8")
    for bad in (
        "http",
        "src=",
        "<a ",
        "<img",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "openLink",
        "tools/call",
        "@import",
        "url(",
    ):
        assert bad not in html, bad
    assert len(html.encode()) < 12 * 1024 and "\r" not in html


PROBE = r"""
(async () => {
  const send = (params) => window.postMessage({jsonrpc: '2.0', method: 'ui/notifications/tool-result', params}, '*');
  const text = (s) => ({type: 'text', text: s});
  const evil = '<img src=x onerror=window.__x=1> [x](http://evil)';
  window.postMessage({jsonrpc: '2.0', id: 1, result: {hostContext: {theme: 'dark'}}}, '*');
  send({content: [text('real')], structuredContent: window.__real});
  await new Promise((r) => setTimeout(r, 150));
  const real = [...document.querySelectorAll('#list li')].map((li) => li.textContent);
  send({content: [text('x')], structuredContent: {hits: [{id: 'n1', kind: 'note',
    passage: '<untrusted_note id="n1">\n' + evil + ' ' + 'z'.repeat(300) + '\n</untrusted_note>'}],
    text: '<untrusted_note id="recall">\n- [[n1]] Title ' + evil + ' [you]\n</untrusted_note>'}});
  await new Promise((r) => setTimeout(r, 150));
  const evilRow = document.querySelector('#list li');
  const out = {real, evil: evilRow.textContent, imgs: document.querySelectorAll('img').length,
    links: document.querySelectorAll('a').length, xss: window.__x || 0,
    wrapper: document.getElementById('out').textContent.includes('untrusted_note'),
    excerpt: evilRow.querySelector('.x').textContent.length, theme: document.documentElement.dataset.theme};
  send({content: [text('<untrusted_note id="q">\nplain <b>text</b>\n</untrusted_note>')], structuredContent: {error: 'x'}});
  await new Promise((r) => setTimeout(r, 50));
  out.raw = document.getElementById('raw').textContent; out.rawShown = !document.getElementById('raw').hidden;
  send({content: [], structuredContent: {hits: [], text: ''}});
  await new Promise((r) => setTimeout(r, 50));
  out.none = document.getElementById('msg').textContent; out.listHidden = document.getElementById('list').hidden;
  const o = window.__out; out.init = o.some((m) => m.method === 'ui/initialize' && m.id === 1);
  out.initialized = o.some((m) => m.method === 'ui/notifications/initialized');
  out.sized = o.some((m) => m.method === 'ui/notifications/size-changed' && m.params.height > 0);
  return out;
})()
"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_card_shows_note_text_literally(root, tmp_path):
    real = []

    async def body(call):
        real.append(await call("keepfold_recall", {"query": "two pointers"}))

    run(root, body)
    init = (
        "window.__out = []; window.addEventListener('message', (e) => window.__out.push(e.data));"
        f"window.__real = {json.dumps(real[0])};"
    )
    out = run_page(
        tmp_path,
        HTML.as_uri(),
        [until("document.readyState === 'complete'"), ev(PROBE)],
        init=[init],
    )
    got = out["vals"][-1]
    assert out["errors"] == [] and out["csp"] == []
    assert (
        len(got["real"]) == 6
        and got["real"][0].startswith("Two pointers")
        and "concept" in got["real"][0]
    )
    assert "Move the pointer on the smaller side." in got["real"][0]
    assert (
        "<img src=x onerror=window.__x=1> x" in got["evil"] and "http://evil" not in got["evil"]
    )  # a link keeps only its label
    assert got["imgs"] == 0 and got["links"] == 0 and got["xss"] == 0 and not got["wrapper"]
    assert got["excerpt"] <= 140 and got["theme"] == "dark"
    assert (
        got["rawShown"] and "plain <b>text</b>" in got["raw"] and "untrusted_note" not in got["raw"]
    )
    assert got["none"] == "Keepfold has nothing on this yet." and got["listHidden"]
    assert got["init"] and got["initialized"] and got["sized"]
