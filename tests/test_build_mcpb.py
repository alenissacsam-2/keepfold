import importlib.util
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_mcpb", ROOT / "scripts" / "build_mcpb.py")
bm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bm)


def read(tmp_path):
    out = bm.build(tmp_path / "x" / "keepfold.mcpb")
    with zipfile.ZipFile(out) as z:
        return json.loads(z.read("manifest.json")), z.namelist()


def test_manifest_has_the_mcpb_0_3_required_fields(tmp_path):
    m, _ = read(tmp_path)
    assert m["manifest_version"] == "0.3"
    for key in ("name", "version", "description", "author", "server"):
        assert m[key]
    assert m["author"]["name"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", m["version"])
    assert m["server"]["type"] in ("node", "python", "binary")


def test_version_is_pyprojects(tmp_path):
    m, _ = read(tmp_path)
    assert f'version = "{m["version"]}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_launches_installed_keepfold_with_the_vault_field(tmp_path):
    m, names = read(tmp_path)
    cfg = m["server"]["mcp_config"]
    assert cfg["command"] == "keepfold"
    assert cfg["args"] == ["mcp", "--vault", "${user_config.vault}"]
    field = m["user_config"]["vault"]
    assert (field["type"], field["required"]) == ("directory", True)
    assert m["server"]["entry_point"] in names  # the bundle holds its entry file


def test_command_is_bare_so_no_build_machine_path_is_embedded(tmp_path):
    m, _ = read(tmp_path)
    cfg = m["server"]["mcp_config"]
    assert cfg["command"] == "keepfold" and "platform_overrides" not in cfg
    assert str(ROOT) not in json.dumps(m)
    assert "PATH" in (ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8").split(".mcpb")[1]


def test_every_user_config_reference_is_declared(tmp_path):
    m, _ = read(tmp_path)
    used = set(re.findall(r"\$\{user_config\.(\w+)\}", json.dumps(m["server"])))
    assert used <= set(m["user_config"])
