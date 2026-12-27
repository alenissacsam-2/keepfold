# ruff: noqa: E501, F811
"""What Chat says about where things go, in a real headless browser (see _web_chat_helpers.py for the page stub):
the two pills state the real setting (local model, cloud processing on, no model; the sources that are on), and
"Nothing left this computer" shows only when the egress record, the one the "What can leave this computer" dialog
reads, shows no automatic call after the question was sent."""

import json

import pytest
from _web_chat_helpers import CHAT_STUB, GROUP, SLOW, Run
from _web_shell_helpers import live, url, wait  # noqa: F401  (url and live are fixtures)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

pytestmark = pytest.mark.usefixtures("home", "fakes")

EGRESS_STUB = r"""
(() => {
  const o = %s;
  window.__r['/api/egress'] = {apps: 0, rows: [
    {module: 'update.py', dest: 'github.com', on: false, loopback: false, switch: 'app.update_check', last_run: null, what: 'w', when: 'w'},
    {module: 'cloudllm.py', dest: 'your cloud model', on: !!o.cloud, loopback: false, switch: 'browse.cloud_processing', last_run: o.ran || null, what: 'w', when: 'w'},
    {module: 'localllm.py', dest: 'localhost', on: null, loopback: true, switch: null, last_run: null, what: 'w', when: 'w'},
  ]};
})();
"""
SOURCES = "window.__r['/api/chat'].settings.sources = {notes: true, chats: true, browsing: false};"
PILLS = "[document.getElementById('chat-model-pill').textContent, document.getElementById('chat-src-pill').textContent]"


def egress(**o):
    return EGRESS_STUB % json.dumps(o)


def pills(tmp_path, url, *init):
    r = Run().ev("p", PILLS)
    return r.go(tmp_path, url, init=[CHAT_STUB, SOURCES, *init])["p"]


def test_the_pills_say_a_local_model_and_the_sources_that_are_on(tmp_path, url):
    assert pills(tmp_path, url, egress()) == [
        "Local model, on this computer",
        "Notes and saved chats",
    ]


def test_the_model_pill_says_so_when_cloud_processing_is_on(tmp_path, url):
    p = pills(tmp_path, url, egress(cloud=True))
    assert p[0] == "Local model, plus cloud processing for browsing"


def test_the_model_pill_never_claims_a_local_model_that_is_missing(tmp_path, url):
    miss = "window.__r['/api/chat'].missing = ['llm'];"
    assert pills(tmp_path, url, miss, egress())[0] == "No local model yet"


ASK = "window.__ask('q', [{t: 'start', model: 'm'}, {t: 'text', s: 'An answer.'}, {t: 'done', seconds: 1}])"
QUIET = "!!document.getElementById('chat-quiet')"


def answered(tmp_path, url, stub):
    r = Run().ev("a", ASK).do(wait(700)).ev("quiet", QUIET)
    return r.go(tmp_path, url, init=[CHAT_STUB, stub])["quiet"]


@SLOW
@GROUP
def test_nothing_left_this_computer_shows_when_no_call_ran_after_the_question(tmp_path, url):
    assert answered(tmp_path, url, egress(ran="2020-01-01T00:00:00Z")) is True


@SLOW
@GROUP
def test_nothing_left_this_computer_is_absent_after_an_egress(tmp_path, url):
    assert answered(tmp_path, url, egress(cloud=True, ran="2999-01-01T00:00:00Z")) is False


@SLOW
@GROUP
def test_the_privacy_card_says_no_model_ran_when_the_model_is_off(tmp_path, url):
    """Row 1 (TRIAGE-UI.md): when the last reply did not run locally, the card's line says no model ran."""
    ask = "window.__ask('q', [{t: 'start', model: 'm'}, {t: 'tok', s: 'An answer.'}, {t: 'src', sources: [], certainty: 'exact', model_off: {say: 'The model is off.', act: 'on'}}, {t: 'done', seconds: 1}])"
    card = "(document.querySelector('#chat-quiet .soft') || {}).textContent"
    r = Run().ev("a", ask).do(wait(700)).ev("card", card)
    assert (
        r.go(tmp_path, url, init=[CHAT_STUB, egress(ran="2020-01-01T00:00:00Z")])["card"]
        == "No model ran; your notes stay here."
    )
