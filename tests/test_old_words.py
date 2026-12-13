"""A28 (D-9): plain words in the text a learner reads that is not React: the dashboard's page and
scripts, and the Python strings of the Status rows and the setup helper (the new build's own screens
are scanned in test_web_sweeps and test_web_egress). Moved out of the retired test_app_js.py."""

import ast
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from web_data import OLD_PLACES, OLD_WORDS

from keepfold.app import status, wizard

pytestmark = pytest.mark.usefixtures("home")
ASSETS = Path(status.__file__).resolve().parents[1] / "assets"
# the few places an old word is not a place name: a job name the page matches on, Obsidian's own
# word for a folder of notes, and the playbook pack for code review
ALLOWED_WORDS = {"Setting up the vault", "An Obsidian vault, a Notion export or a folder of .md "
                 "and .txt notes.", "Review"}
JS_TOKEN = re.compile(r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`"""
                      r"""|//[^\n]*|/\*.*?\*/""", re.DOTALL)


class _Visible(HTMLParser):
    """The text nodes of a page and its aria-label, title, placeholder and alt attributes."""

    def __init__(self):
        super().__init__()
        self.texts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        self.texts += [v for k, v in attrs
                       if k in ("aria-label", "title", "placeholder", "alt") and v]

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.texts.append(data)


def _js_texts(path):
    """The string literals of a script that are words, not identifiers, routes or class names."""
    out = []
    for m in JS_TOKEN.finditer(path.read_text(encoding="utf-8")):
        tok = m.group(0)
        if tok[0] not in "'\"`":
            continue
        s = re.sub(r"\$\{[^}]*\}", " ", tok[1:-1])  # a template's code is not its text
        if (re.fullmatch(r"[a-z][\w.:-]*", s) or s.startswith(("/", "#", ".", "keepfold "))
                or "://" in s or ";" in s):  # an identifier, a route, a URL or shader code
            continue
        out.append(s)
    return out


def test_no_old_words_in_the_dashboard_and_the_servers_strings():
    texts = []
    v = _Visible()
    v.feed((ASSETS / "dashboard.html.tmpl").read_text(encoding="utf-8"))
    texts += v.texts
    for p in (ASSETS / "dashboard.js", ASSETS / "brain3d.js"):
        texts += _js_texts(p)
    # Status rows and the setup helper's lines are the server's words in the same pages
    for p in (status.__file__, wizard.__file__):
        tree = ast.parse(Path(p).read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        texts += [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
                  and isinstance(n.value, str) and id(n) not in docs and " " in n.value
                  and "--vault" not in n.value and "keepfold.vault" not in n.value]
    left = sorted({t.strip()[:100] for t in texts if t.strip() not in ALLOWED_WORDS
                   and (OLD_WORDS.search(t) or OLD_PLACES.search(t))})
    assert left == []
