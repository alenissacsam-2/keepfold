"""keepfold_read takes `me/profile` as well as `profile`: prime and keepfold_patch name me pages
that way, so an AI app that copies the id must not get unknown_id."""

import pytest

from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def test_read_accepts_me_prefix(root):
    c = Keepfold(Vault(root))
    bare = c.keepfold_read("profile")
    assert bare["kind"] == "me"
    assert c.keepfold_read("me/profile")["id"] == "profile"
