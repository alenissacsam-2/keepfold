"""R78: the Helm chart and Dockerfile for the team server. No helm, cluster or download needed;
`helm lint` and `helm template` run only when `helm` is on PATH."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from ruamel.yaml import YAML

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
CHART = DEPLOY / "helm" / "keepfold-business"
DOCKERFILE = DEPLOY / "docker" / "Dockerfile"
TEMPLATES = sorted((CHART / "templates").glob("*.yaml"))


def load(path: Path):
    return YAML(typ="safe").load(path.read_text(encoding="utf-8"))


def text(name: str) -> str:
    return (CHART / "templates" / name).read_text(encoding="utf-8")


def test_chart_and_values_parse():
    chart, values = load(CHART / "Chart.yaml"), load(CHART / "values.yaml")
    assert chart["apiVersion"] == "v2" and chart["name"] == "keepfold-business"
    assert values["replicaCount"] == 1
    assert values["ingress"]["enabled"] is False
    assert values["kms"]["provider"] == ""


def test_security_context_defaults():
    values = load(CHART / "values.yaml")
    pod, ctr = values["podSecurityContext"], values["securityContext"]
    assert pod["runAsNonRoot"] is True and pod["runAsUser"] == 10001
    assert pod["seccompProfile"] == {"type": "RuntimeDefault"}
    assert ctr["readOnlyRootFilesystem"] is True
    assert ctr["allowPrivilegeEscalation"] is False
    assert ctr["capabilities"] == {"drop": ["ALL"]}
    dep = text("deployment.yaml")
    assert dep.count("toYaml .Values.securityContext") == 2  # init container and server
    assert "toYaml .Values.podSecurityContext" in dep
    assert "resources:" in dep and "automountServiceAccountToken: false" in dep


def test_kms_credential_only_from_existing_secret():
    values = load(CHART / "values.yaml")
    assert set(values["kms"]) == {
        "provider",
        "key",
        "endpoint",
        "region",
        "mount",
        "existingSecret",
        "secretKey",
    }
    assert values["kms"]["existingSecret"] == ""
    dep = text("deployment.yaml")
    assert "secretName: {{ $k.existingSecret }}" in dep
    assert "kms-{{ $k.provider }}.key" in dep
    # no chart-made Secret, and no secret-looking value anywhere
    assert not any("kind: Secret" in t.read_text(encoding="utf-8") for t in TEMPLATES)
    assert "existingSecret" in text("configmap.yaml")  # refuses a provider with no secret
    for p in (CHART / "values.yaml", *TEMPLATES):
        for line in p.read_text(encoding="utf-8").splitlines():
            m = re.match(
                r"\s*(\w*(?:password|token|secret|credential)\w*):\s*(\S.*)", line, re.IGNORECASE
            )
            if m and m[1] not in {
                "existingSecret",
                "secretKey",
                "secretName",
                "imagePullSecrets",
                "automountServiceAccountToken",
            }:
                assert m[2].startswith(("#", '""', "{{")), f"{p.name}: {line}"


def test_configmap_holds_no_credential():
    cm = text("configmap.yaml")
    for provider in ("vault", "aws", "azure", "gcp"):
        assert provider in cm
    assert "secretKey" not in cm and "credential" not in cm.replace("never a value here", "")


def test_networkpolicy_egress_dns_only_by_default():
    values = load(CHART / "values.yaml")["networkPolicy"]
    assert values["enabled"] is True and values["egress"]["allowedCIDRs"] == []
    np = text("networkpolicy.yaml")
    assert "Egress" in np and "port: 53" in np
    assert np.count("- to:") == 2  # DNS, then the range over allowedCIDRs
    assert "0.0.0.0/0" not in np


def test_service_and_pvc():
    assert load(CHART / "values.yaml")["service"]["type"] == "ClusterIP"
    assert "PersistentVolumeClaim" in text("pvc.yaml")


def test_dockerfile():
    d = DOCKERFILE.read_text(encoding="utf-8")
    lines = [ln for ln in d.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    users = [ln for ln in lines if ln.startswith("USER ")]
    assert users and not re.search(r"USER\s+(root|0)\b", users[-1])
    assert not re.search(r"^\s*ADD\s+https?://", d, re.MULTILINE | re.IGNORECASE)
    assert "HEALTHCHECK" in d
    froms = [ln for ln in lines if re.match(r"(FROM|COPY --from=\S+?)\s", ln)]
    images = [
        m
        for ln in lines
        for m in re.findall(r"(?:FROM|--from=)\s*(?:=)?(\S+)", ln)
        if "/" in m or ":" in m
    ]
    for image in images:
        assert "@sha256:" in image or "TODO: fill the digest of" in d, image
    assert froms
    assert not re.search(
        r"^\s*(ENV|ARG)\s+\w*(SECRET|TOKEN|PASSWORD|KEY)\w*=", d, re.MULTILINE | re.IGNORECASE
    )


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
def test_helm_lint_and_template(tmp_path):
    kms = tmp_path / "v.yaml"
    kms.write_text(
        "kms: {provider: vault, key: k, endpoint: 'https://v:8200', existingSecret: s}\n",
        encoding="utf-8",
    )
    for args in (["lint", str(CHART)], ["template", "r", str(CHART)]):
        args += ["-f", str(kms)]
        r = subprocess.run(["helm", *args], capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr


def test_replica_guard_and_merge_wired():
    dep = text("deployment.yaml")
    assert "gt (int .Values.replicaCount) 1" in dep and "fail" in dep.splitlines()[0]
    assert "merge_team_yaml.py /config/team.yaml /data/team/team.yaml" in dep
    assert "cp /config/team.yaml" not in dep
    assert "merge_team_yaml.py" in DOCKERFILE.read_text(encoding="utf-8")


def _merge_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "merge_team_yaml", DEPLOY / "docker" / "merge_team_yaml.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_merge_keeps_server_keys_and_configmap_wins(tmp_path):
    merge = _merge_module().merge
    src, dst = tmp_path / "cm.yaml", tmp_path / "root" / "team.yaml"
    dst.parent.mkdir()
    dst.write_text("hosts: [old]\nport: 8443\nbackup_recovery: age1abc\n", encoding="utf-8")
    src.write_text("hosts: [new.example]\nzero_egress: true\n", encoding="utf-8")
    merge(src, dst)
    got = load(dst)
    assert got["backup_recovery"] == "age1abc"  # (a) survives
    assert got["hosts"] == ["new.example"]  # (b) the ConfigMap wins
    assert got["port"] == 8443 and got["zero_egress"] is True
    assert [p.name for p in dst.parent.iterdir()] == ["team.yaml"]  # no temp file left


def test_merge_without_target_is_a_copy(tmp_path):
    src, dst = tmp_path / "cm.yaml", tmp_path / "new" / "team.yaml"
    src.write_text("hosts: [a]\nport: 9000\n", encoding="utf-8")
    _merge_module().merge(src, dst)
    assert load(dst) == {"hosts": ["a"], "port": 9000}


def test_merged_file_loads_in_ee_config(tmp_path):
    cfgmod = pytest.importorskip("keepfold_business.config")
    src, dst = tmp_path / "cm.yaml", tmp_path / "team.yaml"
    dst.write_text("backup_recovery: age1abc\n", encoding="utf-8")
    src.write_text(
        "hosts: [kf.example]\nport: 8443\nzero_egress: true\n"
        "backup_kms: {provider: vault, key: k, endpoint: 'https://v:8200'}\n",
        encoding="utf-8",
    )
    _merge_module().merge(src, dst)
    cfg = cfgmod.load(tmp_path)
    assert cfg.hosts == ("kf.example",) and cfg.backup_kms["provider"] == "vault"
    assert cfg.extra["backup_recovery"] == "age1abc"
