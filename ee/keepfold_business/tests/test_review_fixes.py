"""Review fixes: the access log hides a share token, and the id/label/token patterns refuse a
trailing newline (`re.match` with `$` accepts one)."""

from __future__ import annotations

import kit
import pytest
from keepfold_business import scim, server, tokens
from keepfold_business.store import Store


def test_the_access_log_hides_a_share_token(caplog):
    caplog.set_level("INFO")
    for path in ("/s/SECRETTOKEN", "/api/v1/me"):
        server._log_access({"method": "GET", "path": path, "state": {}}, 200, 0.0)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "SECRETTOKEN" not in text and "/s/*" in text and "/api/v1/me" in text


def test_a_trailing_newline_is_not_part_of_an_id_label_or_token(team_root):
    st = Store(team_root)
    with pytest.raises(ValueError):
        st.spaces_add("hr\n", "x")
    uid = kit.user(st)
    with pytest.raises(ValueError):
        tokens.issue(st, uid, "ci\n")
    with pytest.raises(scim.ScimError):
        scim._email("a@b.test\n")
