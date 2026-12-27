"""Supply-chain check for the E-FAST candidate models, before any download.

For each Hugging Face repo it records the commit sha, the licence, every file with its LFS
sha256 (the pins `semantic/presets.py` uses), and flags: pickle-style weights, `auto_map` /
remote code in config.json, a licence other than MIT, an owner that is not on the allow list.
Read-only: it calls the public API and downloads nothing but the small config.json files.

Usage: `uv run python scripts/supply_check_models.py [--json out.json]` (exit 1 on any flag).
`--download DIR` then fetches, for the repos in `WANTED` only, the listed files at the pinned
commit into DIR (a bench models folder on D:, never ~/.keepfold) and checks each LFS sha256.
"""

import argparse
import hashlib
import json
import sys
import urllib.request

API = "https://huggingface.co/api/models/{}/revision/main?blobs=true"
RAW = "https://huggingface.co/{}/resolve/{}/config.json"
# the model authors themselves: minishlab (model2vec), intfloat (e5), onnx-community (Gemma ONNX),
# hotchpotch (the bekko author's own account, an individual: the only source of that model)
OFFICIAL = {"minishlab", "intfloat", "onnx-community", "hotchpotch"}
REPOS = [
    "minishlab/blink-multilingual-64M",
    "minishlab/potion-multilingual-128M",
    "hotchpotch/bekko-embedding-v1-a8m",
    "intfloat/multilingual-e5-small",
    "onnx-community/embeddinggemma-2-ONNX",
]
# repos the bench downloads (the others are already in .bench/models) and the files it needs
WANTED = {
    "minishlab/blink-multilingual-64M": [
        "config.json",
        "model.safetensors",
        "modules.json",
        "tokenizer.json",
    ],
    "hotchpotch/bekko-embedding-v1-a8m": [
        "config.json",
        "onnx/model.onnx",
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "1_Pooling/config.json",
        "sentence_bert_config.json",
        "modules.json",
    ],
}
PICKLE = (".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt", ".joblib")
# files never downloaded by the bench: other-runtime copies and eval dumps
SKIP_DIRS = ("openvino/", ".eval_results/", "figures/")


def get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def check(repo: str) -> dict:
    info = json.loads(get(API.format(repo)))
    sha = info["sha"]
    lic = next((t[8:] for t in info.get("tags", []) if t.startswith("license:")), "none")
    files = [
        {
            "path": s["rfilename"],
            "size": s.get("size"),
            "sha256": (s.get("lfs") or {}).get("sha256", ""),
        }
        for s in info["siblings"]
        if not s["rfilename"].startswith(SKIP_DIRS)
    ]
    flags = []
    if repo.split("/")[0] not in OFFICIAL:
        flags.append("owner not on the official-org list")
    if lic != "mit":
        flags.append(f"licence tag is {lic}, not mit")
    if info.get("gated"):
        flags.append("gated")
    flags += [
        f"pickle-style file {f['path']} (never downloaded)"
        for f in files
        if f["path"].endswith(PICKLE)
    ]
    for f in files:
        if f["path"] == "config.json":  # root config only; its auto_map would need remote code
            cfg = json.loads(get(RAW.format(repo, sha)))
            if "auto_map" in cfg:
                flags.append("config.json has auto_map (trust_remote_code)")
    has_licence_file = any(f["path"].upper().startswith("LICENSE") for f in files)
    return {
        "repo": repo,
        "sha": sha,
        "licence": lic,
        "licence_file": has_licence_file,
        "files": files,
        "flags": flags,
    }


def download(report: list[dict], dest: str) -> None:
    from pathlib import Path

    from huggingface_hub import hf_hub_download

    for r in report:
        if r["flags"] and r["repo"] in WANTED:
            raise SystemExit(f"{r['repo']} is flagged: no download")
        for name in WANTED.get(r["repo"], []):
            want = next(f for f in r["files"] if f["path"] == name)
            folder = Path(dest) / r["repo"].replace("/", "--")  # the layout fastembed reads
            got = Path(hf_hub_download(r["repo"], name, revision=r["sha"], cache_dir=str(folder)))
            if want["sha256"] and hashlib.sha256(got.read_bytes()).hexdigest() != want["sha256"]:
                raise SystemExit(f"sha256 mismatch: {r['repo']} {name}")
            print(f"ok {r['repo']} {name}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="write the full report (every file pin) here")
    ap.add_argument("--download", help="fetch WANTED files into this folder after a clean check")
    args = ap.parse_args()
    report = [check(r) for r in REPOS]
    for r in report:
        mb = sum(f["size"] or 0 for f in r["files"]) / 1e6
        print(
            f"{r['repo']}  {r['sha'][:12]} lic={r['licence']} files={len(r['files'])} {mb:.0f} MB"
        )
        for flag in r["flags"]:
            print(f"    FLAG: {flag}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1)
    if args.download:
        download(report, args.download)
    return 1 if any(r["flags"] for r in report) else 0


if __name__ == "__main__":
    sys.exit(main())
