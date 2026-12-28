"""E-GBNF (E1.8, arm on-b of E1.8b): grammar off vs on (json_schema, cites may be empty).
uv run python scripts/e18_grammar.py MODEL [port] [out.json]; prereg: E-GBNF.md"""

import json
import random
import statistics
import sys
import time
from pathlib import Path

from keepfold import ask, localllm
from keepfold.chat import turn_words

HERE = Path(__file__).parent
REPEATS = 3
# arm on-b (E1.8b): `cites` may be empty (abstain path), answer capped; hint appended to the
# user message. E1.8's arm on was the same schema with minItems 1, no maxLength, no hint.
ABSTAIN_HINT = (
    ' If no passage bears on the question, answer "I don\'t know from your archive." '
    "and set cites to []."
)


def schema(n: int) -> dict:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "answer",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "answer": {"type": "string", "maxLength": 500},
                    "cites": {
                        "type": "array",
                        "items": {"type": "integer", "enum": list(range(1, n + 1))},
                    },
                },
                "required": ["answer", "cites"],
                "additionalProperties": False,
            },
        },
    }


def passages(qs: list[dict], q: dict) -> tuple[list[dict], int]:
    rng = random.Random(q["id"])
    others = [o for o in qs if o["id"] != q["id"] and o["key"] != q["key"]]
    pick = [q["gold"], q["rival"]] + [o["gold"] for o in rng.sample(others, 2)]
    rng.shuffle(pick)
    found = [
        {"path": f"p{i}", "title": f"Note {i}", "text": t, "kind": "note", "day": None}
        for i, t in enumerate(pick, 1)
    ]
    return found, pick.index(q["gold"]) + 1


def one(runner, q, found, gold, on: bool) -> dict:
    user = ask.prompt(found, q["q"]) + turn_words.CITE
    msgs = [
        {"role": "system", "content": turn_words.SYSTEM.format(today="28 December 2026")},
        {"role": "user", "content": user},
    ]
    url, body = runner._request_body(
        msgs, stream=False, temperature=0.2, max_tokens=700, json_mode=False
    )
    if on:
        # the empty-think prefill is refused under a grammar (400: the grammar rejects the
        # <think> token); `reasoning_effort: none` skips the thinking instead (measured)
        if body["messages"][-1]["role"] == "assistant":
            body["messages"] = body["messages"][:-1]
        body["response_format"] = schema(len(found))
        body["messages"][-1]["content"] += ABSTAIN_HINT
        body["reasoning_effort"] = "none"
    t0 = time.monotonic()
    try:
        out = runner._post(url, body, 300)
        text = out["choices"][0]["message"]["content"] or ""
    except Exception as e:  # noqa: BLE001 - a failed call is a parse failure row
        return {
            "parse_fail": True,
            "acc": False,
            "mis": False,
            "uncited": True,
            "err": str(e)[:80],
            "secs": time.monotonic() - t0,
        }
    secs = time.monotonic() - t0
    text = localllm._clean(text)
    if on:
        try:
            j = json.loads(text)
            ans, cites = str(j["answer"]), [int(c) for c in j["cites"]]
            fail = False
        except ValueError, KeyError, TypeError:
            ans, cites, fail = text, [], True
    else:
        ans, cites = text, sorted(ask.cites(text))
        fail = not cites
    folded = " ".join(ans.casefold().split())
    acc = any(" ".join(k.casefold().split()) in folded for k in q["key"])
    mis = any(c != gold for c in cites)
    return {
        "parse_fail": fail,
        "acc": acc,
        "mis": mis,
        "uncited": not cites,
        "secs": secs,
        "text": text[:300],
    }


def boot(d: list[float], n=10000) -> tuple[float, float, float]:
    rng = random.Random(0)
    m = [statistics.fmean(rng.choices(d, k=len(d))) for _ in range(n)]
    m.sort()
    return statistics.fmean(d), m[int(0.025 * n)], m[int(0.975 * n)]


def main() -> None:
    model = sys.argv[1]
    port = sys.argv[2] if len(sys.argv) > 2 else "1235"
    outp = sys.argv[3] if len(sys.argv) > 3 else f"e18_{model[:12]}.json"
    runner = localllm.Runner("openai", f"http://127.0.0.1:{port}", model)
    qs = json.loads((HERE / "e18_questions.json").read_text(encoding="utf-8"))
    rows = {"off": {}, "on": {}}
    for q in qs:
        found, gold = passages(qs, q)
        for arm in ("off", "on"):
            rows[arm][q["id"]] = [one(runner, q, found, gold, arm == "on") for _ in range(REPEATS)]
        print(q["id"], flush=True)
    res = {"model": model, "rows": rows}
    for key in ("acc", "mis", "parse_fail", "uncited"):
        per = {
            a: [statistics.fmean(float(r[key]) for r in rows[a][q["id"]]) for q in qs] for a in rows
        }
        d = [x - y for x, y in zip(per["on"], per["off"], strict=False)]
        res[key] = {
            "off": statistics.fmean(per["off"]),
            "on": statistics.fmean(per["on"]),
            "diff": boot(d),
        }
    lat = {a: statistics.median(r["secs"] for v in rows[a].values() for r in v) for a in rows}
    res["latency_median_s"] = lat
    Path(outp).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    main()
