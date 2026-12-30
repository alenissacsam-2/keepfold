# ruff: noqa: E501, F811
"""P1-01: Settings > Phone in a real headless Chrome or Edge against the real app routes: no token, no switch; a token is saved and
never shown again; a pairing code shows; the switch turns the bot on; and a fake Telegram on loopback is the only server there is."""

import json

import pytest
from _web_browse_helpers import clean, press, typ, wt
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    live,
    run_page,
    until,
    url,
)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_bot import TOKEN, FakeTelegram

from keepfold import egress
from keepfold.bot import client, state

pytestmark = pytest.mark.usefixtures("home", "fakes")
SWITCH = "#ph-switch [role=switch]"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_phone_page_takes_a_token_shows_a_code_and_switches_the_bot_on(
    tmp_path, url, live, monkeypatch
):
    fake = FakeTelegram()
    monkeypatch.setattr(client, "BASE", fake.base)
    monkeypatch.setattr(client, "POLICY", egress.Policy(public_only=False, allow_http=True))
    try:
        out = run_page(
            tmp_path,
            url + "#settings/phone",
            [
                READY,
                until("!!document.querySelector('#ph-token')", 8000),
                ev("document.querySelector('main h1').textContent"),
                ev(f"!document.querySelector({json.dumps(SWITCH)})"),
                ev("document.querySelector('#ph-leaves').textContent.includes('api.telegram.org')"),
                ev("document.querySelector('#ph-token').type"),
                typ("#ph-token", "nope"),
                press("#ph-steps", "Save token"),
                wt("document.querySelector('#ph-token-e').textContent.includes('not a bot token')"),
                typ("#ph-token", TOKEN),
                press("#ph-steps", "Save token"),
                until(f"{TOASTS}.includes('Token saved.')", 15000),
                until(f"!!document.querySelector({json.dumps(SWITCH)})", 8000),
                ev(f"document.querySelector({json.dumps(SWITCH)}).getAttribute('aria-checked')"),
                press("#ph-steps", "Show a pairing code"),
                until("!!document.querySelector('#ph-code')", 8000),
                ev("document.querySelector('#ph-code').textContent"),
                ev("document.body.textContent.includes(" + json.dumps(TOKEN) + ")"),
                click(SWITCH),
                until(
                    # the switch flips at once; the note says On only after the server has answered
                    "document.querySelector('#ph-main .st-note').textContent === 'On'",
                    8000,
                ),
            ],
            init=[STUB],
        )
    finally:
        fake.srv.shutdown()
        fake.srv.server_close()
    # the browser logs the one refusal this test makes (a token of the wrong shape)
    out["errors"] = [e for e in out["errors"] if "/api/phone/token" not in e]
    clean(out)
    v = out["vals"]
    assert v[2] == "Phone" and v[3] is True and v[4] is True and v[5] == "password"
    assert v[8] == "false" and len(v[10]) == 6 and v[10].isdigit() and v[11] is False
    assert state.enabled() and state.view()["token"] and state.view()["code"] == v[10]
