"""The `model` group: the local embedding model behind semantic recall.

`model download` is the only command that fetches the model (and, on request, the voice model,
the fast-index package or the GPU pack); a recall never downloads. Everything else works on
files already on disk.
"""

import os
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import cachedir, i18n
from keepfold.cli.common import (
    JsonOpt,
    VaultOpt,
    cli_command,
    echo_json,
    open_vault,
    write_config,
)

if TYPE_CHECKING:
    from keepfold.vault import Vault

model_app = typer.Typer(no_args_is_help=True, help="The local embedding model for recall.")


def _dir_mb(d: Path) -> float:
    return sum(p.stat().st_size for p in d.rglob("*") if p.is_file() and not p.is_symlink()) / 1e6


# Trying again restarts the unfinished file: huggingface_hub deletes a partial download (only
# whole files are kept), so no message promises it continues where it stopped.
_AGAIN = " Then try again: the download starts over."


_TLS_SENTENCE = (
    "Your network blocked huggingface.co (common on campus Wi-Fi). Try a phone hotspot or "
    "another network." + _AGAIN
)
_DOWNLOAD_ERRORS = (  # (words in the error, in lower case; the plain sentence), first match wins
    (
        ("no space left", "errno 28", "os error 112", "winerror 112", "not enough space"),
        "Your disk is full: the {model} needs {size} free. Free up some space, then try again.",
    ),
    (
        ("407", "proxy"),
        "Your network's proxy refused the download from huggingface.co (it may need you to sign "
        "in first). Try a phone hotspot or another network." + _AGAIN,
    ),
    (("certificate", "ssl"), _TLS_SENTENCE),
    (
        ("timed out", "timeout"),
        "The download from huggingface.co took too long and stopped. Try a faster or steadier "
        "network." + _AGAIN,
    ),
    (
        (
            "getaddrinfo",
            "name or service",
            "nodename",
            "11001",
            "resolve",
            "connect",
            "unreachable",
            "network",
        ),
        "Could not reach huggingface.co. Check that you are online, or try another network."
        + _AGAIN,
    ),
)


def _download_error(
    e: BaseException,
    seen: list[str],
    model: str = "search model",
    size: str = "about 150 MB",
    mirror: str | None = None,
) -> str:
    """One plain sentence for a failed model download. fastembed swallows the network error and
    raises a bare ValueError, so `seen` (its logged errors) is read along with the chain."""
    from keepfold.vault import VaultError

    if isinstance(e, VaultError) and e.code == "model_mismatch":
        return str(e)  # already a plain sentence
    sentence = _download_sentence(e, seen).format(model=model, size=size)
    return sentence.replace("huggingface.co", mirror) if mirror else sentence


def _download_sentence(e: BaseException, seen: list[str]) -> str:
    if isinstance(e, OSError) and (e.errno == 28 or getattr(e, "winerror", None) == 112):
        return _DOWNLOAD_ERRORS[0][1]
    parts, x = [*seen], e
    while x is not None and len(parts) < 20:
        parts.append(f"{type(x).__name__} {x}")
        x = x.__cause__ or x.__context__
    text = " ".join(parts).lower()
    for words, sentence in _DOWNLOAD_ERRORS:
        if any(w in text for w in words):
            return sentence
    return "The {model} download stopped. Try again later or on another network." + _AGAIN


def _tls_failure(e: BaseException, seen: list[str]) -> bool:
    """Did the download fail on TLS (a network that inspects it)? That is the one failure the
    other transfer path (HF_HUB_DISABLE_XET) can get past."""
    return _download_sentence(e, seen) == _TLS_SENTENCE


def _disable_xet() -> None:
    """Fetch through plain HTTPS from here on: hf_xet's own transfer fails behind some proxies.
    huggingface_hub read the variable at import, so its constant is set too."""
    import sys

    os.environ["HF_HUB_DISABLE_XET"] = "1"
    consts = sys.modules.get("huggingface_hub.constants")
    if consts is not None:
        consts.HF_HUB_DISABLE_XET = True


def _log_download_error(e: BaseException, seen: list[str]) -> Path:
    """The full error, for whoever helps: ~/.keepfold/logs/model-download.log (never printed)."""
    import logging

    path = Path.home() / ".keepfold" / "logs" / "model-download.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    h = logging.FileHandler(path, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log = logging.getLogger("keepfold.model_download")
    log.propagate = False
    log.addHandler(h)
    try:
        log.error("model download failed; fastembed said: %s", " | ".join(seen) or "-", exc_info=e)
    finally:
        log.removeHandler(h)
        h.close()
    return path


def _download_setup() -> None:
    """For this download only: the OS certificate store (campus TLS inspection) and the system
    proxy for hf_xet, which reads only the env."""
    from keepfold._proc import proxy_env

    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001  (certifi's certificates still work off campus)
        pass
    os.environ.update(proxy_env())
    # unless this is set, huggingface_hub fetches its list of AI agents from huggingface.co and
    # adds the agent it detects and the torch version to its User-Agent (read at its import,
    # which comes after this)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def _use_mirror() -> str | None:
    """The opt-in mirror's host (VaultError when `models.mirror` is not an https address),
    said before the download starts; None while the default huggingface.co is used. The pinned
    hashes are checked whatever the host, so a mirror cannot swap the model."""
    from urllib.parse import urlsplit

    from keepfold import semantic

    url = semantic.mirror()
    if url is None:
        return None
    host = urlsplit(url).netloc
    typer.echo(
        f"downloading through your mirror {host} instead of huggingface.co; the files are "
        "checked against Keepfold's pinned hashes"
    )
    return host


def _download_nli(force: bool) -> None:
    """`keepfold model download nli`: the edition's pinned disagreement model, hash-checked.
    Nothing reads it while every form is gated off, so it is refused unless `force`."""
    from keepfold import nli_model, semantic
    from keepfold.vault import VaultError

    s = nli_model.spec()
    mirror = _use_mirror()
    if not any(nli_model.GATE.values()):
        unused = (
            f"The disagreement model ({s.size_mb} MB) is not used yet: no language passed "
            "its gate, so the night check does not run it."
        )
        if not force:
            raise VaultError("invalid_argument", f"{unused} Add --force to download it anyway.")
        typer.echo(unused)
    typer.echo(
        f"model {s.repo} (about {s.size_mb} MB): licence {s.licence}; "
        f"downloading if missing into {semantic.models_dir()} ..."
    )
    try:
        _download_setup()
        nli_model.download(s)
    except Exception as e:  # noqa: BLE001  (a plain sentence, never a traceback)
        typer.echo(
            _download_error(e, [], "disagreement model", f"about {s.size_mb} MB", mirror), err=True
        )
        raise typer.Exit(1) from None
    typer.echo(f"disagreement model ready: {s.size_mb} MB in {semantic.models_dir()}")


def _download_gpu() -> None:
    """`keepfold model download --gpu`: the pack, sealed by a child that imports it."""
    from keepfold.gpu import pack

    try:
        _download_setup()
        pack.install(typer.echo)
    except Exception as e:  # noqa: BLE001  (a plain sentence, never a traceback)
        typer.echo(
            str(e)
            if isinstance(e, RuntimeError)
            else f"The GPU pack install stopped ({type(e).__name__}). Try again later "
            "or on another network.",
            err=True,
        )
        raise typer.Exit(1) from None
    typer.echo(f"GPU pack ready in {pack.folder()}")


@model_app.command("remove")
@cli_command
def model_remove(
    gpu: Annotated[bool, typer.Option("--gpu", help="Delete the GPU pack.")] = False,
) -> None:
    """Delete an optional download. Today only the GPU pack."""
    from keepfold.gpu import pack
    from keepfold.vault import VaultError

    if not gpu:
        raise VaultError("invalid_argument", "Say what to remove: `keepfold model remove --gpu`.")
    try:
        gone = pack.remove()
    except OSError as e:
        typer.echo(
            f"The GPU pack is in use or locked ({type(e).__name__}). Close Keepfold and try again.",
            err=True,
        )
        raise typer.Exit(1) from None
    typer.echo("GPU pack removed" if gone else "no GPU pack installed")


def _download_voice_model() -> None:
    """`model download --voice`: faster-whisper and its local speech model."""
    from keepfold import semantic, voice_memos

    try:
        _download_setup()
        voice_memos.install(typer.echo)
    except Exception as e:  # noqa: BLE001  (a plain sentence, never a traceback)
        typer.echo(
            f"The speech model install stopped ({e}). Try again later or on another network.",
            err=True,
        )
        raise typer.Exit(1) from None
    typer.echo(f"speech model ready in {semantic.models_dir()}")


class _NoVault(Exception):
    """`--ann` found no vault to index: told apart from the install errors below."""


def _download_ann_index(vault: Path | None) -> None:
    """`model download --ann`: the usearch package, then the fast index of every large store."""
    from keepfold import ann_usearch
    from keepfold.vault import VaultError

    try:
        _download_setup()
        ann_usearch.install(typer.echo)
        try:
            n = ann_usearch.build_all(open_vault(vault).root, typer.echo)
        except VaultError as e:
            typer.echo(f"no vault indexed: {e}", err=True)
            raise _NoVault from None
    except _NoVault:  # asked for an index that was not built
        raise typer.Exit(1) from None
    except Exception as e:  # noqa: BLE001  (a plain sentence, never a traceback)
        typer.echo(
            f"The fast index install stopped ({e}). Try again later or on another network.",
            err=True,
        )
        raise typer.Exit(1) from None
    typer.echo(f"fast index ready ({n} store{'s' if n != 1 else ''} above the exact limit built)")


def _fetch_search_model(p: str, models_dir: Path):
    """Download preset `p` if it is missing and seal it; returns its embedder."""
    from keepfold import doctor as doctor_mod
    from keepfold import semantic

    if p == semantic.DEFAULT:
        (models_dir / doctor_mod.MODEL_READY).unlink(missing_ok=True)  # back once this run finishes
        semantic.forget_downloaded()
        typer.echo(f"model {semantic.MODEL}: downloading if missing into {models_dir} ...")
        semantic.prefetch(p)  # the pinned revision first
        embed = (
            semantic.load_embedder(download=True)
            if semantic.chosen() == p
            else semantic.embedder_for(p, download=True)
        )  # --preset fast, meaning chosen
        semantic.seal(p)
        return embed
    s = semantic.PRESETS[p]
    typer.echo(
        f"model {s['model']} ({p}, {s['size']}): licence {s['licence']} "
        f"({s['licence_url']})"
        + (f"; use under {s['policy']} ({s['policy_url']})" if s.get("policy") else "")
    )
    (models_dir / semantic.marker(p)).unlink(missing_ok=True)
    semantic.forget_downloaded()
    typer.echo(f"downloading if missing into {models_dir} ...")
    semantic.prefetch(p)
    embed = semantic.embedder_for(p, download=True)
    semantic.seal(p)
    return embed


def _stop_download(e: Exception, seen: list[str], p: str, mirror: str | None) -> None:
    """Say why the download stopped in one plain sentence and exit 1."""
    from keepfold import semantic

    sentence = _download_error(
        e,
        seen,
        size="about 150 MB" if p == semantic.DEFAULT else semantic.PRESETS[p]["size"],
        mirror=mirror,
    )
    try:
        log = _log_download_error(e, seen)
        sentence += f" Details are in the log: {log}"
    except OSError:  # a full disk may refuse the log too
        pass
    typer.echo(sentence, err=True)
    raise typer.Exit(1) from None


def _download_search_model(vault: Path | None, preset: str | None) -> None:
    """`model download`: fetch the search model, then build the vault's vector cache with it."""
    from keepfold import semantic
    from keepfold.vault import VaultError

    p = _preset(preset or semantic.chosen())
    mirror = _use_mirror()
    seen: list[str] = []
    try:
        from loguru import logger  # fastembed's logger, where its download errors go

        sink = logger.add(lambda m: seen.append(m.record["message"]), level="ERROR")
    except Exception:  # noqa: BLE001
        logger = sink = None
    try:
        _download_setup()
        try:
            embed = _fetch_search_model(p, semantic.models_dir())
        except Exception as first:  # noqa: BLE001
            if not _tls_failure(first, seen) or os.environ.get("HF_HUB_DISABLE_XET") == "1":
                raise
            typer.echo(
                i18n.t("The secure transfer failed; trying once more by the plain route ...")
            )
            _disable_xet()
            embed = _fetch_search_model(p, semantic.models_dir())
    except Exception as e:  # noqa: BLE001  (a plain sentence, never a traceback)
        _stop_download(e, seen, p, mirror)
    finally:
        if sink is not None:
            logger.remove(sink)
    typer.echo(f"model ready: {_dir_mb(semantic.models_dir()):.0f} MB in {semantic.models_dir()}")
    try:
        v = open_vault(vault)
    except VaultError as e:
        typer.echo(f"no vault indexed: {e}", err=True)  # the download itself succeeded: exit 0
        return
    if p == semantic.DEFAULT:
        _build(v, embed)
    elif p == semantic.chosen():
        _build_preset(v, p)
    else:
        typer.echo(
            f"search keeps using {semantic.active(v.root)}; run `keepfold model use {p}` "
            "to switch to it"
        )


ModelDownloadWhat = Annotated[
    str | None,
    typer.Argument(
        help="nli: instead, the optional model of the disagreement check (about 360 MB, "
        "450 MB for the business edition). It is not used yet, so it is refused without --force."
    ),
]

ModelDownloadForce = Annotated[
    bool,
    typer.Option(
        "--force",
        help="With nli: download the disagreement model even though no language uses it yet.",
    ),
]

ModelDownloadVoice = Annotated[
    bool,
    typer.Option(
        "--voice",
        help="Instead: install faster-whisper and download the local speech model "
        "for voice memos (about 150 MB).",
    ),
]

ModelDownloadAnn = Annotated[
    bool,
    typer.Option(
        "--ann",
        help="Instead: install the usearch package (about 2 MB) for the fast "
        "search index of a very large vault, and build the index.",
    ),
]

ModelDownloadGpu = Annotated[
    bool,
    typer.Option(
        "--gpu",
        help="Instead: the optional GPU pack for NVIDIA cards on Windows and Linux "
        "(about 1.2 GB from pypi.org; NVIDIA's licence applies to its "
        "libraries).",
    ),
]

ModelDownloadPreset = Annotated[
    str | None,
    typer.Option(
        "--preset",
        help="fast or meaning; default: the one chosen with `keepfold model "
        "use` (fast until then).",
    ),
]


@model_app.command("download")
@cli_command
def model_download(
    what: ModelDownloadWhat = None,
    vault: VaultOpt = None,
    *,
    voice: ModelDownloadVoice = False,
    ann: ModelDownloadAnn = False,
    gpu: ModelDownloadGpu = False,
    preset: ModelDownloadPreset = None,
    force: ModelDownloadForce = False,
) -> None:
    """Download the embedding model once, then build the vault's vector cache."""
    from keepfold.vault import VaultError

    if gpu and (what is not None or voice or ann):
        raise VaultError(
            "invalid_argument", "--gpu stands alone: run it without a name, --voice or --ann."
        )
    if gpu:
        _download_gpu()
    elif what is not None:
        if what != "nli":
            raise VaultError(
                "invalid_argument",
                f"Nothing to download called {what[:40]!r}: "
                "use `nli`, or no name for the search model.",
            )
        _download_nli(force)
    elif voice:
        _download_voice_model()
    elif ann:
        _download_ann_index(vault)
    else:
        _download_search_model(vault, preset)


def _preset(name: str) -> str:
    """`name` when it is a search model preset, else VaultError invalid_argument."""
    from keepfold import semantic
    from keepfold.vault import VaultError

    if name not in semantic.PRESETS:
        raise VaultError(
            "invalid_argument", f"No preset {name[:40]!r}: use {' or '.join(semantic.PRESETS)}."
        )
    return name


def _build_preset(v: Vault, p: str) -> None:
    """semantic.build of preset `p` for `v` (background work), lines as it goes."""
    from keepfold import semantic

    semantic.drop_idle(float("inf"))  # this process's copy of another model: not needed now
    typer.echo(
        f"building the {p} index in the background; search keeps using "
        f"{semantic.active(v.root)} until it is complete"
    )
    out = semantic.build(v, p, say=typer.echo)
    typer.echo(
        f"{p}: {out['pages']} pages, {out['chunks']} chunks"
        + ("" if out["complete"] else "; not complete yet: run `keepfold model build` again")
    )


def _build(v: Vault, embed) -> None:
    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    t = time.perf_counter()
    shown = [t]

    def progress(done: int, total: int) -> None:
        if time.perf_counter() - shown[0] >= 30 or done == total:
            shown[0] = time.perf_counter()
            typer.echo(f"  {done}/{total} chunks, {time.perf_counter() - t:.0f}s")

    dim = len(embed(["keepfold"])[0])
    ids, _, start, _ = semantic.vectors(
        Index(v, Catalog.load(v)), embed, dim, save_every=60, progress=progress
    )
    cache = semantic.store_rel(semantic.CACHE, semantic.model_of(embed, dim))
    typer.echo(
        f"indexed {len(ids)} pages, {len(start)} chunks in "
        f"{time.perf_counter() - t:.1f}s -> {cachedir.at(v.root, cache)}"
    )


@model_app.command("build")
@cli_command
def model_build(vault: VaultOpt = None) -> None:
    """Build the vault's whole vector cache.

    Builds every chunk (a recall builds only a second's worth). Saves each minute; run it again to
    resume. Never downloads. Then, when the chosen search model (`keepfold model use`) is downloaded
    but not in use yet, builds its index in the background; search switches to it once it is
    complete."""
    from keepfold import semantic
    from keepfold.vault import VaultError

    semantic.ARENA = True  # a short-lived bulk build: the arena's speed, its memory ends with us
    v = open_vault(vault)
    embed, p = semantic.embedder_at(v.root), semantic.chosen()
    if embed is None and not semantic.downloaded(p):
        raise VaultError("invalid_argument", semantic.NOT_SET_UP)
    if embed is not None:
        _build(v, embed)
    if semantic.active(v.root) != p and semantic.downloaded(p):
        _build_preset(v, p)


def _model_state(v: Vault | None) -> dict:
    """What `model status` reports as plain data; `v` is None when no vault is set."""
    from keepfold import nli_model, semantic

    root = v.root if v is not None else None
    used, chosen = semantic.active_model(root), semantic.chosen()
    active, d, spec = semantic.active(root), semantic.models_dir(), nli_model.spec()
    state = {
        "model": used,
        "ready": semantic.embedder_at(root) is not None,
        "dir": d,
        "size_mb": _dir_mb(d),
        "chosen": chosen,
        "in_use": active,
        "nli_repo": spec.repo,
        "nli_ready": nli_model.state(spec) == "ready",
        "nli_forms": [f for f, on in nli_model.GATE.items() if on],
        "has_vault": v is not None,
        "progress": None,
        "vectors": None,
    }
    if v is None:
        return state
    if chosen != active:
        state["progress"] = {"downloaded": semantic.downloaded(chosen)} | (
            semantic.progress(v, chosen) if semantic.downloaded(chosen) else {}
        )
    cache = cachedir.at(v.root, semantic.store_rel(semantic.CACHE, used))
    if cache.exists():
        state["vectors"] = {"path": cache, "size_bytes": cache.stat().st_size}
    return state


def _print_model_state(s: dict) -> None:
    if s["ready"]:
        typer.echo(f"model {s['model']}: ready, {s['size_mb']:.0f} MB in {s['dir']}")
    else:
        typer.echo(f"model {s['model']}: not downloaded; run `keepfold model download`")
    typer.echo(f"search model: {s['chosen']} chosen, {s['in_use']} in use")
    typer.echo(
        f"disagreement model {s['nli_repo']}: "
        + (
            "ready"
            if s["nli_ready"]
            else "not downloaded, rules only; run `keepfold model download nli`"
        )
        + f"; forms on: {', '.join(s['nli_forms']) or 'none'}"
    )
    if not s["has_vault"]:
        return
    if g := s["progress"]:
        if not g["downloaded"]:
            typer.echo(f"{s['chosen']}: not downloaded; run `keepfold model download`")
        else:
            typer.echo(
                f"{s['chosen']} index: {g['pages'][0]} of {g['pages'][1]} pages, "
                f"{g['browse'][0]} of {g['browse'][1]} browse pages, {g['items'][0]} of "
                f"{g['items'][1]} visit items; run `keepfold model build` to go on"
            )
    if cache := s["vectors"]:
        typer.echo(f"vectors: {cache['path']} ({cache['size_bytes'] / 1e6:.1f} MB)")
    else:
        typer.echo(i18n.t("vectors: not built yet (built on the first recall)"))


@model_app.command("status")
@cli_command
def model_status(json_out: JsonOpt = False, vault: VaultOpt = None) -> None:
    """Show whether the model is downloaded and the vector cache size.

    Also the chosen search model, the one search uses now and how far the chosen one's index is
    built."""
    from keepfold.vault import VaultError

    try:
        v = open_vault(vault)
    except VaultError:
        v = None
    state = _model_state(v)
    if json_out:
        echo_json(_model_json(state))
    else:
        _print_model_state(state)


def _model_json(s: dict) -> dict:
    """The same facts with paths as text and sizes in megabytes."""
    out = {**s, "dir": str(s["dir"]), "size_mb": round(s["size_mb"], 1) if s["ready"] else None}
    if s["vectors"]:
        out["vectors"] = {
            "path": str(s["vectors"]["path"]),
            "size_mb": round(s["vectors"]["size_bytes"] / 1e6, 1),
        }
    return out


@model_app.command("use")
@cli_command
def model_use(
    preset: Annotated[
        str,
        typer.Argument(
            help="fast (the default: English, small and quick) or meaning (better at meaning and "
            "at Hindi and Malayalam; a bigger download and more memory)."
        ),
    ],
    vault: VaultOpt = None,
) -> None:
    """Choose the search model.

    Never downloads and never rebuilds by itself: search switches once the chosen model is
    downloaded and its index built, and keeps the one it uses until then."""
    from keepfold import semantic
    from keepfold.app import wizard
    from keepfold.vault import VaultError

    p = _preset(preset)
    write_config(search_model=p)
    s = semantic.PRESETS[p]
    typer.echo(
        f"search model: {p} ({s['model']}; {s['languages']}; {s['size']} to download, "
        f"{s['ram']} of memory)"
    )
    if p != semantic.DEFAULT and (gb := wizard._ram_gb()) is not None and gb < 8:
        typer.echo(
            f"warning: this computer has {gb:g} GB of memory, under the 8 GB {p} is "
            "meant for; the PC may slow down while it builds its index"
        )
    try:
        root = open_vault(vault, upgrade=False).root
    except VaultError:
        root = None
    now = semantic.active(root)
    if now == p:
        typer.echo(f"search uses {p} now")
    elif not semantic.downloaded(p):
        typer.echo(
            f"not downloaded yet: run `keepfold model download`; search keeps using {now} meanwhile"
        )
    else:
        typer.echo(
            f"its index is not built yet: run `keepfold model build`; search keeps using "
            f"{now} until it is complete"
        )


def _prune_candidates(v: Vault | None) -> tuple[list[Path], list[Path]]:
    """(model folders, store files) of the search models that are neither chosen nor in use."""
    from keepfold import semantic
    from keepfold.browse import items
    from keepfold.browse import vectors as browse_vectors

    keep = {semantic.chosen(), semantic.active(v.root if v else None)}
    # the English reranker removed in 0.9.0 (no gain by benchmark): its old download goes too
    old = semantic.models_dir() / semantic._folder("Xenova/ms-marco-MiniLM-L-6-v2")
    models, stores = [old] if old.is_dir() else [], []
    for p in semantic.PRESETS:
        if p in keep:
            continue
        models += semantic.model_files(p)
        for rel in (semantic.CACHE, browse_vectors.CACHE, items.CACHE):
            db = semantic.store_rel(rel, semantic.PRESETS[p]["model"])
            stores += [
                f
                for s in ("", "-wal", "-shm")
                if v and (f := cachedir.at(v.root, f"{db}{s}")).is_file()
            ]
    return models, stores


@model_app.command("prune")
@cli_command
def model_prune(
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Delete them; without it, only say what would go.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Delete the search models you did not choose, with their indexes.

    Deletes the indexes and the downloaded files, never those of the one search uses now."""
    from keepfold import semantic
    from keepfold.vault import VaultError

    try:
        v = open_vault(vault, upgrade=False)
    except VaultError:
        v = None
    models, stores = _prune_candidates(v)
    if not models and not stores:
        typer.echo(i18n.t("nothing to prune"))
        return
    mb = sum(_dir_mb(f) if f.is_dir() else f.stat().st_size / 2**20 for f in models + stores)
    for f in models + stores:
        typer.echo(f"  {f}")
    if not yes:
        typer.echo(f"{mb:.0f} MB would be freed; run again with --yes to delete them")
        return
    for f in stores:
        v.remove(f)  # under the vault's lock
    for f in models:
        shutil.rmtree(f) if f.is_dir() else f.unlink()
    semantic.forget_downloaded()
    typer.echo(f"freed {mb:.0f} MB")
