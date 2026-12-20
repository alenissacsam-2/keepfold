"""Write the CLDR-made fields of the language packs in src/keepfold/assets/lang/.

    uv run python scripts/lang_build.py --cldr path/to/cldr-json

`--cldr` is the folder a cldr-json release zip (cldr-<version>-json-full.zip, unicode-org/cldr-json)
was unpacked into. Nothing is downloaded. For each language below it sets `@meta.name`,
`@meta.sources.cldr`, `dates.weekdays`, `dates.months` and `digits`, and creates a missing pack with
its `@meta` and `script.ranges`. Every other field of an existing pack is kept as written.
The output is committed, so the app needs no CLDR at run time.
"""

import argparse
import json
from pathlib import Path

from keepfold import langpack

# code -> English name, scripts, Unicode blocks of the native script (first one is the main block;
# none for a language written in Latin letters only)
LANGUAGES = {
    "bn": ("Bengali", ["Beng", "Latn"], ["0980-09FF"]),
    "ur": ("Urdu", ["Arab", "Latn"], ["0600-06FF"]),
    "mr": ("Marathi", ["Deva", "Latn"], ["0900-097F"]),
    "te": ("Telugu", ["Telu", "Latn"], ["0C00-0C7F"]),
    "ta": ("Tamil", ["Taml", "Latn"], ["0B80-0BFF"]),
    "ne": ("Nepali", ["Deva", "Latn"], ["0900-097F"]),
    "bho": ("Bhojpuri", ["Deva"], ["0900-097F"]),
    "mai": ("Maithili", ["Deva"], ["0900-097F"]),
    "kok": ("Konkani", ["Deva"], ["0900-097F"]),
    "sat": ("Santali", ["Olck"], ["1C50-1C7F"]),
    "doi": ("Dogri", ["Deva"], ["0900-097F"]),
    "brx": ("Bodo", ["Deva"], ["0900-097F"]),
    "sa": ("Sanskrit", ["Deva"], ["0900-097F"]),
    "fa": ("Persian", ["Arab"], ["0600-06FF"]),
    # mni (Manipuri in Meitei Mayek) is not here: CLDR 49 has it only in Bengali script, so its
    # pack is written by hand (see the README)
    "sd": ("Sindhi", ["Arab"], ["0600-06FF"]),
    "ks": ("Kashmiri", ["Arab"], ["0600-06FF"]),
    # Latin-script languages: no `script.ranges` (they would claim the English letters too)
    "sw": ("Swahili", ["Latn"], []),
    "id": ("Indonesian", ["Latn"], []),
    "vi": ("Vietnamese", ["Latn"], []),
    "gu": ("Gujarati", ["Gujr", "Latn"], ["0A80-0AFF"]),
    "kn": ("Kannada", ["Knda", "Latn"], ["0C80-0CFF"]),
    "or": ("Odia", ["Orya", "Latn"], ["0B00-0B7F"]),
    "pa": ("Punjabi", ["Guru", "Latn"], ["0A00-0A7F"]),
    "si": ("Sinhala", ["Sinh", "Latn"], ["0D80-0DFF"]),
    "as": ("Assamese", ["Beng"], ["0980-09FF"]),
}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # Monday first, like date.weekday()
OUT = Path(__file__).resolve().parent.parent / "src" / "keepfold" / "assets" / "lang"


def _json(cldr: Path, package: str, *parts: str) -> dict:
    path = cldr.joinpath(package, *parts)
    return json.loads(path.read_text(encoding="utf-8"))


def cldr_fields(cldr: Path, code: str, version: str) -> dict:
    """The generated values of one language, read from the unpacked release."""
    cal = _json(cldr, "cldr-dates-full", "main", code, "ca-gregorian.json")["main"][code]
    gregorian = cal["dates"]["calendars"]["gregorian"]
    days = gregorian["days"]["format"]["wide"]
    months = gregorian["months"]["format"]["wide"]
    numbers = _json(cldr, "cldr-numbers-full", "main", code, "numbers.json")["main"][code]
    system = numbers["numbers"]["otherNumberingSystems"]["native"]
    systems = _json(cldr, "cldr-core", "supplemental", "numberingSystems.json")["supplemental"]
    names = _json(cldr, "cldr-localenames-full", "main", code, "languages.json")["main"][code]
    return {
        "name": names["localeDisplayNames"]["languages"][code],
        "version": version,
        "weekdays": [days[d] for d in WEEKDAYS],
        "months": [months[str(m)] for m in range(1, 13)],
        "digits": systems["numberingSystems"][system]["_digits"],
    }


def merge(pack: dict, code: str, cldr: dict) -> dict:
    """`pack` (possibly empty) with the generated fields set and the hand-written ones kept."""
    english, scripts, ranges = LANGUAGES[code]
    meta = {
        "code": code,
        "english": english,
        "name": cldr["name"],
        "scripts": scripts,
        "status": "machine draft",
        "reviewed": [],
        "sources": {},
        **pack.get("@meta", {}),
    }
    meta["name"] = cldr["name"]
    meta["sources"] = {**meta["sources"], "cldr": cldr["version"]}
    dates = pack.get("dates", {})
    dates = {
        "weekdays": cldr["weekdays"],
        "months": cldr["months"],
        **{k: v for k, v in dates.items() if k not in ("weekdays", "months")},
    }
    script = {**({"ranges": ranges} if ranges else {}), **pack.get("script", {})}
    merged = {
        **pack,
        "@meta": meta,
        **({"script": script} if script else {}),
        "dates": dates,
        "digits": cldr["digits"],
    }
    return {k: merged[k] for k in langpack.FIELDS if k in merged}


def build(cldr_dir: Path, out_dir: Path) -> list[Path]:
    """Write every pack into `out_dir`; returns the files."""
    version = _json(cldr_dir, "cldr-core", "package.json")["version"]
    written = []
    for code in LANGUAGES:
        path = out_dir / f"{code}.json"
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        pack = merge(old, code, cldr_fields(cldr_dir, code, version))
        text = json.dumps(pack, indent=2, ensure_ascii=False) + "\n"
        path.write_bytes(text.encode("utf-8"))  # bytes: LF on every platform
        written.append(path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cldr", type=Path, required=True, help="unpacked cldr-json release")
    parser.add_argument("--out", type=Path, default=OUT, help="pack folder (default: the shipped)")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for path in build(args.cldr, args.out):
        print(path)


if __name__ == "__main__":
    main()
