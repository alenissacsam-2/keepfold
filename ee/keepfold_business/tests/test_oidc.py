"""OIDC sign-in (B4, G8, threat 10) against the in-suite provider: code + PKCE + state + nonce,
every id_token check, and binding on (issuer, sub). No sockets: the provider is a fake opener
behind kb/egress.py."""

from __future__ import annotations

import time
from urllib.parse import parse_qs, urlsplit

import idp as idpmod
import jwt
import kit
import pytest
from keepfold_business import audit, egress, oidc, web_auth
from keepfold_business.config import TeamConfig
from keepfold_business.policy import Denied

ISS = idpmod.ISSUER


@pytest.fixture
def team_cfg():
    return TeamConfig(
        hosts=("team.test", "localhost"),
        oidc=({"issuer": ISS, "client_id": idpmod.CLIENT, "name": "Firm"},),
    )


@pytest.fixture
def idp(monkeypatch):
    p = idpmod.Idp()
    monkeypatch.setattr(egress, "_OPENER", p)
    monkeypatch.setattr(egress, "_private", lambda url: True)  # idp.test is "on the LAN"
    for cache in (oidc._docs, oidc._jwks, oidc._pending):
        cache.clear()
    monkeypatch.setattr(web_auth, "limiter", web_auth.local_auth.Limiter())
    return p


@pytest.fixture
def client(https_app, idp):
    return https_app([web_auth.routes()])


@pytest.fixture
def ann(team_root):
    st = kit.store(team_root)
    return st, kit.user(st, "ann")


def start(client) -> tuple[str, dict]:
    r = client.get("/auth/oidc/start?p=0", follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    return loc, {k: v[0] for k, v in parse_qs(urlsplit(loc).query).items()}


def flow(client, idp, *, sub="sub-1", email="ann@firm.test", verified=True):
    loc, q = start(client)
    code = idp.authorize(loc, sub=sub, email=email, email_verified=verified)
    return client.get(f"/auth/oidc/callback?code={code}&state={q['state']}", follow_redirects=False)


def signed_in(client) -> str | None:
    r = client.get("/auth/session")
    return r.json()["user_id"] if r.status_code == 200 else None


def test_g8_code_pkce_state_nonce_end_to_end(client, idp, ann, team_root):
    st, uid = ann
    r = client.get("/auth/oidc/start?p=0", follow_redirects=False)
    cookie = r.headers["set-cookie"]
    assert "kf_oidc=" in cookie and "samesite=lax" in cookie.lower() and "secure" in cookie.lower()
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) == 43
    assert len(q["state"]) >= 43 and len(q["nonce"]) >= 43 and q["state"] != q["nonce"]
    assert q["redirect_uri"] == "https://team.test/auth/oidc/callback"
    assert "code_verifier" not in r.headers["location"]
    code = idp.authorize(r.headers["location"], sub="sub-1", email="ann@firm.test")
    done = client.get(f"/auth/oidc/callback?code={code}&state={q['state']}")
    assert done.status_code == 200 and 'http-equiv="refresh"' in done.text
    assert "samesite=strict" in done.headers["set-cookie"].lower()
    assert signed_in(client) == uid
    assert st.identities_get(ISS, "sub-1")["user_id"] == uid
    audit.flush(team_root)
    assert "auth.signin" in [x["action"] for x in audit.rows(team_root, {}, 0, 50)]
    # every request went to the provider, through egress, and nowhere else
    assert {u.split("?")[0] for _, u in idp.calls} == {
        ISS + "/.well-known/openid-configuration",
        ISS + "/jwks",
        ISS + "/token",
    }


def test_state_must_match_the_browser_and_is_used_once(client, idp, ann):
    loc, q = start(client)
    code = idp.authorize(loc)
    client.cookies.delete("kf_oidc")  # another browser: no cookie
    r = client.get(f"/auth/oidc/callback?code={code}&state={q['state']}")
    assert r.status_code == 401 and signed_in(client) is None
    loc, q = start(client)
    code = idp.authorize(loc)
    jar = client.cookies.get("kf_oidc")
    r = client.get(f"/auth/oidc/callback?code={code}&state=forged{q['state']}")
    assert r.status_code == 401 and signed_in(client) is None
    client.cookies.set("kf_oidc", jar, domain="team.test", path="/auth/oidc/")
    r = client.get(f"/auth/oidc/callback?code={code}&state={q['state']}")
    assert r.status_code == 200  # a forged state spends nothing; the real one still works


def test_a_state_is_spent_by_its_first_callback(client, idp, ann):
    loc, q = start(client)
    code = idp.authorize(loc)
    jar = client.cookies.get("kf_oidc")
    assert client.get(f"/auth/oidc/callback?code={code}&state={q['state']}").status_code == 200
    client.cookies.set("kf_oidc", jar, domain="team.test", path="/auth/oidc/")
    code2 = idp.authorize(loc)
    again = client.get(f"/auth/oidc/callback?code={code2}&state={q['state']}")
    assert again.status_code == 401


def test_provider_error_and_unknown_provider(client, idp, ann):
    loc, q = start(client)
    r = client.get(f"/auth/oidc/callback?error=access_denied&state={q['state']}")
    assert r.status_code == 401
    assert client.get("/auth/oidc/start?p=9", follow_redirects=False).status_code == 502


@pytest.mark.parametrize(
    "change",
    [
        {"aud": "someone-else"},
        {"iss": "https://evil.test"},
        {"nonce": "x" * 43},
        {"nonce": None},
        {"exp": int(time.time()) - 3600},
        {"iat": int(time.time()) + 3600},
        {"iat": int(time.time()) - 3600, "exp": int(time.time()) + 600},
        {"sub": None},
        {"aud": [idpmod.CLIENT, "other"]},
        {"exp": None},
        {"iat": None},
    ],
    ids=lambda c: ",".join(f"{k}={'drop' if v is None else 'bad'}" for k, v in c.items()),
)
def test_every_id_token_claim_is_checked(client, idp, ann, change):
    idp.token_claims = change
    assert flow(client, idp).status_code == 401
    assert signed_in(client) is None


def test_aud_list_with_azp_is_fine(client, idp, ann):
    idp.token_claims = {"aud": [idpmod.CLIENT, "other"], "azp": idpmod.CLIENT}
    assert flow(client, idp).status_code == 200


@pytest.mark.parametrize("how", ["none", "hs256", "other_key", "wrong_kid", "ec_as_rsa"])
def test_signatures_and_algorithms(client, idp, ann, how):
    if how == "none":
        idp.sign_with = (None, "none")
    elif how == "hs256":
        idp.sign_with = ("a-shared-secret-of-enough-length-000", "HS256")
    elif how == "other_key":
        idp.sign_with = (idpmod.other_rsa_key(), "RS256")
    elif how == "wrong_kid":
        idp.sign_with = (idpmod.other_rsa_key(), "RS256")
        idp.token_header = {"kid": "nope"}
    else:  # an EC key, published under the RSA key's kid
        idp.sign_with = (idpmod.ec_key(), "ES256")
    assert flow(client, idp).status_code == 401
    assert signed_in(client) is None


def test_a_rotated_key_is_fetched_once_by_kid(client, idp, ann):
    assert flow(client, idp).status_code == 200
    idp.key, idp.kid = idpmod.other_rsa_key(), "k2"  # the provider rotates its key
    oidc._jwks.clear()
    client.cookies.clear()
    assert flow(client, idp).status_code == 200


def test_discovery_must_name_the_configured_issuer(client, idp, ann):
    idp.discovery_extra = {"issuer": "https://evil.test"}
    assert client.get("/auth/oidc/start?p=0", follow_redirects=False).status_code == 502


def test_client_secret_is_sent_as_basic_auth(https_app, idp, ann, team_root, team_cfg):
    (team_root / "server" / "oidc-secret.txt").write_text("s3cret\n", encoding="utf-8")
    idp.secret = "s3cret"
    cfg = TeamConfig(
        hosts=team_cfg.hosts,
        oidc=({**team_cfg.oidc[0], "client_secret_file": "server/oidc-secret.txt"},),
    )
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    with TestClient(
        build_app(team_root, cfg, [web_auth.routes()]), base_url="https://team.test"
    ) as c:
        assert flow(c, idp).status_code == 200
    idp.secret = "other"
    with TestClient(
        build_app(team_root, team_cfg, [web_auth.routes()]), base_url="https://team.test"
    ) as c:
        assert flow(c, idp).status_code == 401  # no secret sent: the provider refuses


def test_zero_egress_refuses_a_provider_outside_the_lan(client, idp, ann, monkeypatch):
    monkeypatch.setattr(egress, "_private", lambda url: False)
    assert client.get("/auth/oidc/start?p=0", follow_redirects=False).status_code == 502
    assert idp.calls == []  # refused before any request


# ---- binding (threat 10) -------------------------------------------------------------------


def test_bind_rules(team_root):
    st = kit.store(team_root)
    ann = kit.user(st, "ann")
    assert oidc.bind(st, ISS, "s1", "ann@firm.test", email_verified=True) == ann
    # (issuer, sub) is the person: a changed email still signs in as ann
    assert oidc.bind(st, ISS, "s1", "renamed@firm.test", email_verified=True) == ann
    for args in (
        (ISS, "s2", "ann@firm.test", True),  # ann has an identity already
        ("https://idp2.test", "s1", "ann@firm.test", True),  # same email elsewhere
        (ISS, "s3", "stranger@firm.test", True),  # never added: no self-join
        (ISS, "", "x@firm.test", True),
    ):
        with pytest.raises(Denied):
            oidc.bind(st, args[0], args[1], args[2], email_verified=args[3])
    bob = kit.user(st, "bob")
    with pytest.raises(Denied):
        oidc.bind(st, ISS, "s4", "bob@firm.test", email_verified=False)
    with pytest.raises(Denied):
        oidc.bind(st, ISS, "s4", "bob@firm.test", email_verified=True, domains=("other.test",))
    assert (
        oidc.bind(st, ISS, "s4", "BOB@firm.test", email_verified=True, domains=("firm.test",))
        == bob
    )


def test_bind_activates_the_invited_and_refuses_the_disabled(team_root):
    st = kit.store(team_root)
    ivy = kit.user(st, "ivy", status="invited")
    assert oidc.bind(st, ISS, "s-ivy", "ivy@firm.test", email_verified=True) == ivy
    assert st.users_get(ivy)["status"] == "active"
    st.users_set(ivy, status="disabled")
    with pytest.raises(Denied) as e:
        oidc.bind(st, ISS, "s-ivy", "ivy@firm.test", email_verified=True)
    assert e.value.code == "disabled"


def test_unverified_email_at_the_provider_signs_no_one_in(client, idp, ann):
    assert flow(client, idp, verified=False).status_code == 401
    idp.token_claims = {"email_verified": "true"}  # some providers send text
    client.cookies.clear()
    assert flow(client, idp, verified=False).status_code == 200


def test_check_id_token_directly(idp, team_cfg):
    oidc._jwks.clear()
    now = int(time.time())
    claims = {
        "iss": ISS,
        "aud": idpmod.CLIENT,
        "sub": "s",
        "nonce": "n",
        "iat": now,
        "exp": now + 60,
    }
    tok = jwt.encode(claims, idp.key, algorithm="PS256", headers={"kid": idp.kid})
    got = oidc.check_id_token(
        tok, issuer=ISS, client_id=idpmod.CLIENT, nonce="n", jwks_uri=ISS + "/jwks", cfg=team_cfg
    )
    assert got["sub"] == "s"
    with pytest.raises(oidc.OidcError):
        oidc.check_id_token(
            "not.a.token",
            issuer=ISS,
            client_id=idpmod.CLIENT,
            nonce="n",
            jwks_uri=ISS + "/jwks",
            cfg=team_cfg,
        )
