"""`llm.grammar`: the constrained answer path of Runner.stream (E-GBNF, docs/benchmarks/localllm.md)."""

import json

from keepfold import flags, localllm


class Fake(localllm.Runner):
    def __init__(self, content):
        super().__init__("openai", "http://127.0.0.1:9", "m")
        self.content, self.bodies = content, []

    def _post(self, url, body, timeout):
        self.bodies.append(body)
        return {"choices": [{"message": {"content": self.content}}]}


MSGS = [{"role": "user", "content": "q"}]


def test_on_gives_answer_with_marks(monkeypatch):
    monkeypatch.setattr(flags, "llm_grammar", lambda: True)
    r = Fake(json.dumps({"answer": "14 March", "cites": [2, 3]}))
    assert "".join(r.stream(MSGS, cite_n=4)) == "14 March [2, 3]"
    body = r.bodies[0]
    assert body["reasoning_effort"] == "none" and body["messages"][-1]["role"] == "user"
    assert body["response_format"]["json_schema"]["schema"]["properties"]["cites"]["items"][
        "enum"
    ] == [1, 2, 3, 4]


def test_bad_json_gives_nothing(monkeypatch):
    monkeypatch.setattr(flags, "llm_grammar", lambda: True)
    assert list(Fake("not json").stream(MSGS, cite_n=2)) == []


def test_off_never_posts_a_schema(monkeypatch):
    monkeypatch.setattr(flags, "llm_grammar", lambda: False)
    r = Fake("x")
    try:
        list(r.stream(MSGS, cite_n=2, timeout=0.1))
    except Exception:  # noqa: BLE001 - the unreachable address: only that no schema was posted
        pass
    assert not r.bodies
