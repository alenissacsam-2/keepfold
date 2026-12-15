"""R39: `privacy.local_model_only: true` in config.yaml. Only a local model gets context over
MCP, no cloud model path runs, and nothing but loopback entries may reach outside. Temp HOME and
vault only."""

import json

import anyio
import pytest
from conftest import note
from mcp import Client
from mcp.types import Implementation

from keepfold import access, cloudllm, egress, mcp_server, profiles, taint
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
ON = "privacy:\n  local_model_only: true\n"
NET = "app:\n  update_check: true\nbrowse:\n  cloud_processing: true\nweb:\n  agent_fetch: true\n"


def _config(home, text):
    p = home / ".keepfold" / "config.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.fixture
def vroot(tmp_path):
    r = tmp_path / "vault"
    (r / ".keepfold").mkdir(parents=True)
    note(r, "me/core.md", "id: core\n", "# Core\n\n## Core\n- Call me Sam.\n")
    note(
        r,
        "projects/quokka.md",
        "id: quokka\ntitle: Quokka app\nstatus: active\n"
        "summary: CANARY-PROJ-4Q a quokka tracker.\n",
        "# Quokka app\n\nquokka tracker",
    )
    return r


def _sweep_as(root, client):
    server = mcp_server.build_server(Vault(root))

    async def main():
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:
            out = []
            for name, args in (
                ("keepfold_find", {"query": "quokka"}),
                ("keepfold_prime", {"prompt": "tell me about quokka"}),
                ("keepfold_read", {"id": "quokka"}),
            ):
                r = await c.call_tool(name, args)
                out.append(r.structured_content or str(r.content))
            return json.dumps(out)

    return anyio.run(main)


def test_off_changes_nothing(home, vroot):
    assert taint.local_model_only() is False
    assert "CANARY-PROJ-4Q" in _sweep_as(vroot, "claude-code")


def test_a_cloud_client_gets_no_pages_and_a_local_one_still_does(home, vroot):
    _config(home, ON)
    assert taint.local_model_only() is True
    cloud = _sweep_as(vroot, "claude-code")
    assert "CANARY-PROJ-4Q" not in cloud and "Call me Sam" not in cloud  # not even the core
    local = _sweep_as(vroot, "lmstudio")
    assert "CANARY-PROJ-4Q" in local and "Call me Sam" in local


@pytest.mark.parametrize(
    "text",
    [
        "privacy:\n  local_model_only: yes please\n",
        "privacy: on\n",
        "privacy:\n  local_model_only: false\n",
        "[broken",
    ],
)
def test_only_the_literal_true_turns_it_on(home, text):
    _config(home, text)
    assert taint.local_model_only() is False


def test_the_cloud_audience_is_refused(home, monkeypatch):
    assert access.may_see("cloud_model", "cloud", "note", cloud_opt_in=True)
    monkeypatch.setenv("TEST_CLOUD_KEY", "k")
    cfg = {"cloudllm": {"provider": "openai", "model": "gpt-x", "api_key_env": "TEST_CLOUD_KEY"}}
    assert cloudllm.find(cfg) is not None
    _config(home, ON)
    assert not access.may_see("cloud_model", "cloud", "note", cloud_opt_in=True)
    assert cloudllm.find(cfg) is None


def test_egress_allows_only_loopback_entries(home):
    _config(home, NET)
    assert egress.allowed("cloudllm.py") and egress.allowed("update.py")
    assert not any("local model only" in line.lower() for line in egress.summary())
    _config(home, NET + ON)
    for e in egress.REGISTRY:
        assert egress.allowed(e.module) is e.loopback, e.module
    assert any("local model only" in line.lower() for line in egress.summary())


def test_a_cloud_client_has_no_scopes_at_all(home):
    _config(home, ON)
    data = profiles.DEFAULT
    assert profiles.scopes_of(data, "claude-code") == []
    assert profiles.scopes_for(data, "claude-code") == frozenset()
    assert profiles.scopes_of(data, "mcp") == []
    assert profiles.scopes_of(data, "lmstudio") == ["all"]


def test_editing_the_file_flips_the_value(home):
    assert taint.local_model_only() is False  # no file
    _config(home, ON)
    assert taint.local_model_only() is True
    _config(home, "privacy:\n  local_model_only: false\n")  # a different size
    assert taint.local_model_only() is False
    _config(home, ON)
    assert taint.local_model_only() is True
    with taint.pinned({}):  # a pinned config bypasses the cache
        assert taint.local_model_only() is False
    assert taint.local_model_only({"privacy": {"local_model_only": True}}) is True
    (home / ".keepfold" / "config.yaml").unlink()
    assert taint.local_model_only() is False
