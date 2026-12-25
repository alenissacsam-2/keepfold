"""The `llm` group for the optional local model (Ollama, LM Studio or llama.cpp).

Loopback only: a non-loopback address or a cloud model in the config is refused. `status` is
read-only; only `start` starts a runner. Nothing here downloads a model.
"""

from __future__ import annotations

import time
from typing import Annotated, NamedTuple

import typer

from keepfold import i18n, taint
from keepfold.cli.common import JsonOpt, cli_command, echo_json

llm_app = typer.Typer(no_args_is_help=True, help="The optional local LLM (loopback only).")


def _local_llm(config: dict | None = None, background: bool = False):
    """The loopback runner, or None (no runner, or a bad localllm.url, said on stderr)."""
    try:
        from keepfold import localllm

        return localllm.find(config, background=background)
    except ImportError:
        return None
    except ValueError as e:  # a non-loopback localllm.url is refused
        typer.echo(f"local LLM not used: {e}", err=True)
        return None


def _print_lmstudio(st: dict) -> None:
    ids = ", ".join(str(r.get("identifier")) for r in st["loaded"]) or "none"
    srv = f"on port {st['port']}" if st["port"] else "off"
    typer.echo(f"LM Studio: server {srv}, loaded: {ids}")


class _Probe(NamedTuple):
    loaded: bool | None  # the model is loaded in LM Studio; None when LM Studio is not asked
    tested: bool  # the runner was pinged (not when a ping would make LM Studio load the model)
    seconds: float | None  # the one-token ping's time; None when untested or unanswered


def _probe(runner, st: dict | None) -> _Probe:
    """Ping the runner once, unless LM Studio would load the model for the ping."""
    loaded = None
    if st is not None and st["port"]:
        loaded = any(
            runner.model.lower() == str(r.get("identifier", "")).lower() for r in st["loaded"]
        )
        if not loaded:  # a ping would make LM Studio load it
            return _Probe(loaded, False, None)
    return _Probe(loaded, True, runner.ping())


def _print_latency(probe: _Probe) -> None:
    if probe.loaded is not None:
        typer.echo(f"loaded in LM Studio: {'yes' if probe.loaded else 'no'}")
    if not probe.tested:
        typer.echo(i18n.t("latency: not tested; run `keepfold llm start` to load it"))
    elif probe.seconds is None:
        typer.echo(i18n.t("latency: no answer"))
    else:
        typer.echo(f"latency (1 token): {probe.seconds:.2f} s")


@llm_app.command("status")
def llm_status(json_out: JsonOpt = False) -> None:
    """Show which local runner answers: Ollama, llama.cpp or LM Studio.

    Looks on loopback for the runner, the model, the port, whether LM Studio has it loaded, and runs
    a one-token latency test. Read-only: it never starts LM Studio's server or loads a model
    (`keepfold llm start` does). Never downloads."""
    from keepfold import localllm

    conf = taint.config()
    cfg = conf.get("localllm")
    cfg = cfg if isinstance(cfg, dict) else {}
    config = {
        "runner": cfg.get("runner") or "auto",
        "model": cfg.get("model") or "any",
        "enabled": localllm.enabled(),
    }
    got = localllm.status(conf)  # read-only: never starts LM Studio or loads a model
    st = got["lmstudio"]
    if json_out:
        _echo_status_json(config, got)
        return
    typer.echo(
        f"config: runner {config['runner']}, model {config['model']}, "
        f"{'on' if config['enabled'] else 'off'}"
    )
    if st is not None:
        _print_lmstudio(st)
    if got["error"]:  # a non-loopback localllm.url or a cloud model is refused
        typer.echo(f"local LLM not used: {got['error']}", err=True)
    if (runner := got["runner"]) is None:
        typer.echo(
            "no local LLM found (Ollama on 127.0.0.1:11434, LM Studio with "
            "localllm.runner: lmstudio, or llama.cpp / LM Studio at localllm.url, holding "
            "localllm.model if set). Optional; to add one, install Ollama and run: "
            "ollama pull qwen3.5:2b. Installed but "
            "stopped? Run `keepfold llm start`."
        )
        return
    typer.echo(f"found: {runner.describe()}")
    if not localllm.enabled():
        typer.echo(
            "not used by `keepfold browse import` until you add `localllm: {enabled: true}` "
            "to ~/.keepfold/config.yaml"
        )
    _print_latency(_probe(runner, st))


def _echo_status_json(config: dict, got: dict) -> None:
    """`llm status --json`: the config, LM Studio's state, the runner found and its ping."""
    st, runner = got["lmstudio"], got["runner"]
    probe = _probe(runner, st) if runner is not None else None
    echo_json(
        {
            "config": config,
            "lmstudio": None
            if st is None
            else {"port": st["port"], "loaded": [str(r.get("identifier")) for r in st["loaded"]]},
            "error": got["error"],
            "runner": runner.describe() if runner is not None else None,
            "loaded_in_lmstudio": probe.loaded if probe else None,
            "latency_tested": probe.tested if probe else False,
            "latency_seconds": probe.seconds if probe else None,
        }
    )


@llm_app.command("start")
@cli_command
def llm_start(
    runner: Annotated[
        str | None,
        typer.Option(
            help="ollama (recommended) or lmstudio; default: localllm.runner, else ollama."
        ),
    ] = None,
) -> None:
    """Start an installed local runner and wait until it answers.

    Ollama (its app, else `ollama serve`) or LM Studio (`lms server start`). Never installs or
    downloads."""
    from keepfold.app import wizard
    from keepfold.gpu import client
    from keepfold.vault import VaultError

    if runner is None:
        cfg = taint.config().get("localllm")
        runner = cfg.get("runner") if isinstance(cfg, dict) else None
        runner = runner if runner in wizard.RUNNERS else "ollama"
    client.yield_now()  # a GPU embedding run goes on the CPU before a model loads
    try:
        out = wizard.start(runner)
    except ValueError as e:
        raise VaultError("invalid_argument", str(e)) from None
    for line in out["lines"]:
        typer.echo(line)
    if not out["ok"]:
        raise typer.Exit(1)


@llm_app.command("test")
def llm_test() -> None:
    """Send the runner one made-up prompt; print its answer and time.

    The prompt is synthetic: it never contains your data."""
    runner = _local_llm()
    if runner is None:
        typer.echo(i18n.t("no local LLM found; see `keepfold llm status`"))
        raise typer.Exit(1)
    typer.echo(f"runner: {runner.describe()}")
    text, labels = "Dijkstra shortest path tutorial", ["programming", "cooking", "sports"]
    typer.echo(f"classify: {text!r} as one of {', '.join(labels)}")
    t = time.perf_counter()
    got = runner.classify(text, labels)
    took = time.perf_counter() - t
    typer.echo(f"answer: {got[0]} (confidence {got[1]:.2f})" if got else "answer: none valid")
    typer.echo(f"time: {took:.2f} s")
    if not got:  # the runner answered with nothing valid: the test failed
        raise typer.Exit(1)
