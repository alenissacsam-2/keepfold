"""P1-09: a failed install names its cause in plain words (certificate, offline, 407 proxy,
disk full, antivirus), each read from the error text uv or Windows really prints."""

import sys

import pytest

if sys.platform != "win32":
    pytest.skip("KeepfoldSetup.exe (installer/) is Windows only", allow_module_level=True)

import setup_errors
from _installer_helpers import setup_names, setup_processes

REAL = {
    "certificate": (
        "error: Failed to fetch: `https://pypi.org/simple/mcp/`\n  Caused by: Request failed "
        "after 3 retries\n  Caused by: error sending request for url\n  Caused by: client "
        "error (Connect)\n  Caused by: invalid peer certificate: UnknownIssuer"
    ),
    "proxy": "error: Failed to download `mcp`\n  Caused by: HTTP status client error (407 Proxy "
    "Authentication Required) for url (https://files.pythonhosted.org/x.whl)",
    "disk": "error: failed to write file `C:\\Users\\a\\x.pyd`: There is not enough space on "
    "the disk. (os error 112)",
    "antivirus": "error: failed to remove file `C:\\Keepfold\\bin\\keepfold.exe`: The process "
    "cannot access the file because it is being used by another process. (os error 32)",
    "offline": "error: Failed to fetch: `https://pypi.org/simple/mcp/`\n  Caused by: dns error: "
    "No such host is known. (os error 11001)",
}


@pytest.mark.parametrize(
    "kind,word",
    [
        ("certificate", "certificate"),
        ("proxy", "407"),
        ("disk", "disk is full"),
        ("antivirus", "antivirus"),
        ("offline", "reach the internet"),
    ],
)
def test_each_real_error_text_gets_its_plain_cause(kind, word):
    assert word in setup_errors.cause(REAL[kind])


def test_an_unknown_error_has_no_cause():
    assert setup_errors.cause("error: Failed to parse the lock file") is None


def test_run_adds_the_cause_to_the_setup_error():
    child = f"import sys; print({REAL['certificate']!r}, file=sys.stderr); raise SystemExit(2)"
    with pytest.raises(setup_names.SetupError) as e:
        setup_processes.run([sys.executable, "-c", child], {}, lambda s: None)
    assert "stopped with exit code 2." in str(e.value) and "certificate was refused" in str(e.value)
