"""Print the six-form tables of docs/benchmarks/forms.md from the committed MemLife score files.

uv run python scripts/forms_table.py
"""

import json
from pathlib import Path

RIV = Path(__file__).resolve().parent.parent / "docs" / "benchmarks" / "rivals"
FORMS = ["en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh-hani"]
# The provenance stratum needs origin, which the rivals lack: left out of every pooled number.
STRATA = [1, 2, 3, 4, 5, 7, 8, 10, 17, 18, 20]


def pooled(cells: dict, form: str) -> tuple[float, int]:
    """Question-weighted pass^5 over STRATA for one form (or 'all')."""
    got = [cells[f"S{s}/{form}"] for s in STRATA if f"S{s}/{form}" in cells]
    n = sum(c[1] for c in got)
    return 100 * sum(c[0] * c[1] for c in got) / n, n


def table(path: str) -> None:
    systems = json.loads((RIV / path).read_text(encoding="utf-8"))["systems"]
    print(f"\n{path}\n\n| system | " + " | ".join(FORMS) + " | all |\n|" + "---|" * 8)
    for name, s in systems.items():
        row = [f"{pooled(s['strata'], f)[0]:.1f}" for f in [*FORMS, "all"]]
        print(f"| {name} | " + " | ".join(row) + " |")
    print(f"\nn per form: {pooled(systems['keepfold']['strata'], 'en')[1]}")


def keepfold_strata() -> None:
    k = json.loads((RIV / "scores-24w.json").read_text(encoding="utf-8"))["systems"]["keepfold"]
    print("\n| stratum | " + " | ".join(FORMS) + " | all |\n|" + "---|" * 8)
    for s in [1, 2, 3, 4, 5, 7, 8, 9, 10, 17, 18, 20]:
        row = [f"{100 * k['strata'][f'S{s}/{f}'][0]:.1f}" for f in [*FORMS, "all"]]
        print(f"| S{s} | " + " | ".join(row) + " |")


if __name__ == "__main__":
    table("scores-24w.json")
    table("scores-6w.json")
    keepfold_strata()
