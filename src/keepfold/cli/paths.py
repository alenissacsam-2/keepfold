"""`keepfold paths`: the learning paths, one line each, or one path in detail. Read only; the
same fold as the dashboard's Study page (planner.paths). Note text goes through render.plain."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault
from keepfold.cli.root import app, examples

if TYPE_CHECKING:
    from keepfold.planner.paths import LearningPath


def _fold(vault: VaultOpt) -> tuple[list[LearningPath], dict, dict[str, dict], date]:
    """(paths, concept states, assessments by id, today) of the vault."""
    from keepfold import levels, planner
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog, local_day

    v = open_vault(vault)
    catalog, today = Catalog.load(v), date.fromisoformat(local_day(datetime.now(UTC)))
    states, _ = planner.current_states(v, today.isoformat(), catalog)
    pcs = levels.problem_concepts(v)
    activity = planner.study_activity(list(EventLog(v).iter_events()), pcs)
    found = planner.paths(
        v,
        catalog,
        hide=planner.hidden(v, catalog),
        pcs=pcs,
        today=today,
        activity=lambda: activity,
    )
    return found, states, {a["id"]: a for a in planner.assessments(v)}, today


def plain(text: str, limit: int = 120) -> str:
    """render.plain, imported on use: the CLI's start-up must not load it (test_cli_contract)."""
    from keepfold.render import plain as strip

    return strip(text, limit)


def _solid(path: LearningPath, states: dict) -> int:
    """Concepts Solid on a checked answer; Practiced ones count apart (_practiced)."""
    from keepfold import levels  # on use: the CLI's start-up must not load it

    return sum(levels.state_name(states.get(c)) == "solid" for c in path.concepts)


def _practiced(path: LearningPath, states: dict) -> int:
    from keepfold import levels

    return sum(levels.state_name(states.get(c)) == "practiced" for c in path.concepts)


def _solid_text(path: LearningPath, states: dict) -> str:
    n = _practiced(path, states)
    return f"{_solid(path, states)} Solid" + (f", {n} practiced" if n else "")


def _steps(path: LearningPath) -> tuple[int, int]:
    return sum(p.done for p in path.phases), sum(p.left for p in path.phases)


def _next_test(path: LearningPath, tests: dict[str, dict], today: date) -> str | None:
    """The soonest pending test of the path that is not past, as 'title (day)'."""
    ahead = sorted(
        (t for i in path.tests if (t := tests.get(i)) and t["outcome"] in (None, "pending")),
        key=lambda t: t["date"] or "9999",
    )
    due = [t for t in ahead if t["date"] and t["date"][:10] >= today.isoformat()]
    t = (due or [None])[0]
    return None if t is None else f"{_test_name(t)} ({t['date'][:10]})"


def _test_name(test: dict) -> str:
    return plain(
        test["title"] or " ".join(filter(None, (test["company"], test["kind"]))) or test["id"]
    )


def _line(path: LearningPath, states: dict, tests: dict, today: date) -> str:
    done, left = _steps(path)
    phase = path.current
    where = (
        f"phase {path.phases.index(phase) + 1} {plain(phase.title, 40)}" if phase else path.status
    )
    nxt = _next_test(path, tests, today)
    return (
        f"{path.id}: {plain(path.title, 60)} | {where} | steps {done} done, {left} left | "
        f"concepts {_solid_text(path, states)} of {len(path.concepts)}"
        + (f" | next test: {nxt}" if nxt else "")
    )


def _detail(path: LearningPath, states: dict, tests: dict, today: date) -> list[str]:
    done, left = _steps(path)
    out = [f"{plain(path.title, 120)} ({path.kind}, {path.status})"]
    if path.summary:
        out.append(plain(path.summary, 160))
    out.append(
        f"Steps: {done} done, {left} left. "
        f"Concepts: {_solid_text(path, states)} of {len(path.concepts)}."
    )
    if path.deadline:
        out.append(f"Deadline: {path.deadline}")
    out.append("Phases:")
    for n, p in enumerate(path.phases, 1):
        here = "  <- you are here" if p is path.current else ""
        nxt = f"; next: {plain(p.step, 80)}" if p.step else ""
        out.append(
            f"  {n}. {plain(p.title, 80)} [{p.status}] {p.done} done, {p.left} left{nxt}{here}"
        )
    if nxt := _next_test(path, tests, today):
        out.append(f"Next test: {nxt}")
    for c in path.companies:
        stages = ", ".join(a["stage"] or "?" for a in c.applications)
        out.append(f"Company {plain(c.name, 60)}{' (closed)' if c.closed else ''}: {stages}")
    return out


@app.command("paths", epilog=examples("keepfold paths", "keepfold paths placement"))
@cli_command
def paths_cmd(
    path_id: Annotated[str | None, typer.Argument(help="A path id: show it in detail.")] = None,
    json_out: JsonOpt = False,
    vault: VaultOpt = None,
) -> None:
    """Your learning paths: where you are in each, or one path in detail."""
    from keepfold.vault import VaultError

    found, states, tests, today = _fold(vault)
    if path_id is not None:
        found = [p for p in found if p.id == path_id]
        if not found:
            raise VaultError("unknown_id", f"No learning path '{path_id}'; run `keepfold paths`.")
    if json_out:
        echo_json(
            [
                {
                    "id": p.id,
                    "title": plain(p.title),
                    "status": p.status,
                    "steps": dict(zip(("done", "left"), _steps(p), strict=True)),
                    "concepts": {
                        "solid": _solid(p, states),
                        "practiced": _practiced(p, states),
                        "total": len(p.concepts),
                    },
                    "next_test": _next_test(p, tests, today),
                }
                for p in found
            ]
        )
    elif path_id is not None:
        typer.echo("\n".join(_detail(found[0], states, tests, today)))
    elif found:
        typer.echo("\n".join(_line(p, states, tests, today) for p in found))
    else:
        typer.echo(
            i18n.t("No learning paths yet. Add a track with `path`, or tell Claude your plan.")
        )
