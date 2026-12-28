"""What the brain map keeps on disk: the layout, the last blob and the build memo.

All three are view caches under `.keepfold/`, written through the vault. `refresh` is the
night pass that brings the memo's nearest-page table up to date; `_blob_key` ties the stored
blob to its inputs."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import sys
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np

from keepfold import cachedir, semantic
from keepfold.events import EventLog, local_day
from keepfold.vault import VaultError

from . import (
    bridges,
    inlobe,
    lobe_geometry,
    lobe_groups,
    lobe_regions,
    neighbours,
    page_room,
    vectors,
    volume,
)

__all__ = [
    "VERSION",
    "REVISION",
    "LAYOUT",
    "ADDED_DAYS",
    "PARAMS_HASH",
    "BLOB",
    "MEMO",
    "_CODE",
    "_num",
    "_read_layout",
    "_parse_layout",
    "_blob_key",
    "_read_blob",
    "_write_blob",
    "_memo_text",
    "_knn_json",
    "_knn_load",
    "_write_memo",
    "_put_memo",
    "_read_memo",
    "_memo_knn",
    "_if_current",
    "_PART",
    "refresh",
    "_now",
    "_recent",
    "_day",
    "BORN0",
    "_born_days",
    "_first_seen",
    "_stamp_born",
]

log = logging.getLogger(__name__)

VERSION = 3

REVISION = 2  # of the layout code: a bump relays every vault out once

LAYOUT = ".keepfold/brain-layout.json"

ADDED_DAYS = 30  # the blob carries the `added` stamps of this many days (the app's growth moment)

PARAMS_HASH = hashlib.sha256(
    json.dumps(
        [
            VERSION,
            REVISION,
            volume.HEMI,
            volume.TEMPORAL,
            volume.CEREBELLUM,
            volume.STEM,
            volume.SMOOTH,
            volume.GROOVE,
            volume.FOLD,
            volume.BOX,
            volume.SAMPLES,
            volume.MARGIN,
            lobe_regions.GAP,
            lobe_regions.AREA_EXP,
            lobe_regions.SPREAD,
            lobe_regions.LLOYD,
            lobe_regions.LLOYD_STEP,
            lobe_regions.TIES,
            lobe_regions.TIE_PULL,
            lobe_regions.TOUCH,
            lobe_regions.FILL,
            inlobe.FIT,
            inlobe.FILL_OT,
            volume.RING_Y,
            volume.RING_R,
            volume.RING_W,
            inlobe.KNN,
            inlobe.NEG,
            inlobe.EPOCHS,
            page_room.RELAX,
            page_room.RELAX_ROUNDS,
            lobe_groups.GROUP_MIN,
            lobe_groups.GROUP_MAX,
            lobe_groups.GROUP_ROUNDS,
            lobe_groups.GROUP_GAP,
            lobe_groups.GROUP_SEEDS,
            lobe_groups.GROUP_JACCARD,
            lobe_groups.GROUP_AGREE,
            page_room.DOT,
            page_room.HUB_SHARE,
            page_room.DRAWN_PX,
            page_room.TIGHT,
            page_room.APART_ROUNDS,
            page_room.APART_SLACK,
            page_room.APART_SPOTS,
        ]
    ).encode()
).hexdigest()[:16]

# the last blob the app's home built and a digest of everything it was built from (inputs,
# constants, this file, the release), so a cold start whose digest matches reads it instead
# of building again (a view cache, as LAYOUT is)
BLOB = ".keepfold/brain-blob.json"

# what that build kept in `memo` (the lobe geometry, each lobe's groups, the nearest pages), under
# the same digest: the process that read the blob reads it back for its next build (a view cache)
MEMO = ".keepfold/brain-memo.json"

try:  # every module of the package counts, as the one file did before the split
    _CODE_BYTES = b"".join(f.read_bytes() for f in sorted(Path(__file__).parent.glob("*.py")))
    _CODE = [hashlib.sha256(_CODE_BYTES).hexdigest(), version("keepfold")]
except OSError, PackageNotFoundError:  # a frozen build: the constants and inputs still count
    _CODE = []


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _read_layout(root, memo: dict | None = None) -> tuple[str, dict | None]:
    """The stored layout's text, and the layout when it is valid for these parameters.
    `memo` keeps the parsed layout while its file is unchanged; callers get a copy whose
    `pages` and `lobes` they may change."""
    key = vectors._stamp(cachedir.at(root, LAYOUT))
    hit = memo.get("layout") if memo is not None else None
    if hit is None or hit[0] != key or key is None:
        hit = (key, *_parse_layout(root))
        if memo is not None:
            memo["layout"] = hit
    text, st = hit[1], hit[2]
    return text, st and {**st, "pages": dict(st["pages"]), "lobes": dict(st["lobes"])}


def _parse_layout(root) -> tuple[str, dict | None]:
    try:
        text = (cachedir.at(root, LAYOUT)).read_text(encoding="utf-8")
        st = json.loads(text)
    except OSError, ValueError:
        return "", None
    ok = (
        isinstance(st, dict)
        and st.get("version") == VERSION
        and st.get("params_hash") == PARAMS_HASH
        and isinstance(st.get("pages"), dict)
        and isinstance(st.get("lobes"), dict)
        and all(
            isinstance(v, list)
            and len(v) == 5
            and all(map(_num, v[:3]))
            and isinstance(v[3], str)
            and v[4] in (0, 1)
            for v in st["pages"].values()
        )
        and all(isinstance(e, dict) for e in st["lobes"].values())
    )
    sited = (
        {
            i: e["body"]
            for i, e in st["lobes"].items()
            if e.get("body") in volume.PARTS
            and isinstance(e.get("site"), list)
            and len(e["site"]) == 3
            and all(map(_num, e["site"]))
            and _num(e.get("w"))
        }
        if ok
        else {}
    )
    ok = ok and all(
        e.get("body") == "ring"
        or i in sited
        or (isinstance(e.get("host"), str) and sited.get(e["host"]) == e.get("body"))
        for i, e in st["lobes"].items()
    )
    return text, st if ok else None


def _submodules() -> list:
    """Every module of this package (not the package itself, whose names are copies)."""
    return [m for name, m in sorted(sys.modules.items()) if name.startswith(f"{__package__}.")]


def _blob_key(inputs: tuple, pages: list[dict]) -> str:
    """The digest of what a blob is built from: `build`'s memo inputs, the pages' titles and
    dates (group names, a new page's day), every public constant of the package (a test may
    change one) and `_CODE`."""
    consts = {
        k: v
        for module in _submodules()
        for k, v in vars(module).items()
        if k.isupper() and not k.startswith("_") and isinstance(v, (int, float, str, tuple, set))
    }
    return hashlib.sha256(
        json.dumps(
            [_CODE, consts, inputs, [(p["title"], p.get("date")) for p in pages]],
            sort_keys=True,
            default=sorted,
        ).encode()
    ).hexdigest()


def _read_blob(root, key: str) -> dict | None:
    """The stored blob when its digest is `key`: its `added` cut to the last ADDED_DAYS days
    now, and no relayout (its layout is stored); None otherwise."""
    try:
        got = json.loads((cachedir.at(root, BLOB)).read_text(encoding="utf-8"))
        if not isinstance(got, dict) or got.get("key") != key:
            return None
        out = got["out"]
        return {
            **out,
            "nodes": {**out["nodes"], "added": _recent(got["added"])},
            "stats": {**out["stats"], "relayout": False},
        }
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return None


def _write_blob(vault, key: str, out: dict, added: dict) -> None:
    try:
        vault.write_text(
            cachedir.at(vault.root, BLOB),
            json.dumps({"key": key, "added": added, "out": out}, separators=(",", ":")),
        )
    except (VaultError, OSError) as e:  # a view cache: the next cold start builds the brain
        log.warning("brain blob not saved: %s", e)


def _memo_text(data) -> str:
    return json.dumps(data, separators=(",", ":"))


def _knn_json(knn: tuple) -> list:
    k, keys, dig, idx, sim = knn
    return [
        k,
        keys,
        lobe_geometry._b64(dig, "u1"),
        lobe_geometry._b64(idx, "<u4"),
        lobe_geometry._b64(sim, "<f4"),
    ]


def _knn_load(data: list, keys: list[str] | None = None) -> tuple:
    """`memo["knn"]` from its stored form (the older form has no keys: they are `keys`). Shapes
    and indices are checked: a file is never trusted to be the size it says."""

    def arr(s, dtype, *shape):
        return np.frombuffer(base64.b64decode(s), dtype).reshape(*shape).astype(dtype.lstrip("<"))

    k, *rest = data
    if len(rest) == 4:
        keys = rest[0]
    elif keys is None or len(rest) != 3:
        raise ValueError("nearest-page table without its keys")
    dig, idx, sim = rest[-3:]
    if not isinstance(k, int) or not isinstance(keys, list) or k < 0 or len(set(keys)) != len(keys):
        raise ValueError("nearest-page table")
    n = len(keys)
    out = (
        k,
        keys,
        arr(dig, "u1", n, 16),
        arr(idx, "<u4", n, k).astype(np.int64),
        arr(sim, "<f4", n, k),
    )
    if n and k and (out[3].max() >= n or not np.isfinite(out[4]).all()):
        raise ValueError("nearest-page table out of range")
    return out


def _write_memo(vault, key: str, memo: dict) -> None:
    """MEMO for the blob stored under `key`: `memo`'s lobe geometry (its mesh is the blob's),
    each lobe's groups and nearest-page search (its keys and rows' digests), and a digest of all
    that, so a file changed since (a forget's sweep) is not read."""
    regions, centre, anchor, normal, area, _, color, vol = memo["geometry"][1]
    body = {
        b: [lobe_geometry._b64(s, "<f8"), lobe_geometry._b64(wt, "<f8")]
        for b, _, s, wt, _ in regions.values()
    }
    _put_memo(
        vault,
        key,
        {
            "geometry": [
                memo["geometry"][0],
                body,
                [[r, b, j, lobe_geometry._b64(q, "<f8")] for r, (b, j, _, _, q) in regions.items()],
                *(lobe_geometry._b64(a, "<f8") for a in (centre, anchor, normal, area)),
                color,
                vol,
            ],
            "groups": [
                [i, d.hex(), None if g is None else lobe_geometry._b64(g, "<i8")]
                for (i, d), g in memo["groups"].items()
            ],
            "knn": _knn_json(memo["knn"]),
        },
    )


def _put_memo(vault, key: str, data: dict) -> None:
    text = _memo_text(data)
    try:
        vault.write_text(
            cachedir.at(vault.root, MEMO),
            f'{{"key":"{key}","sum":"{hashlib.sha256(text.encode()).hexdigest()}","memo":{text}}}',
        )
    except (VaultError, OSError) as e:  # a view cache: the next first build computes them
        log.warning("brain memo not saved: %s", e)


def _arr(s: str, dtype: str, *shape: int) -> np.ndarray:
    """An array stored as base64 text."""
    return np.frombuffer(base64.b64decode(s), dtype).reshape(*shape).astype(dtype.lstrip("<"))


def _read_memo(root, memo: dict, knn_only: bool = False) -> None:
    """MEMO back into `memo` when it is unchanged since it was written. Its geometry, groups
    and nearest pages only when it was stored with the blob this process read (`memo["blob"]`,
    `memo["out"]`); with `knn_only`, just the nearest-page table, which is a function of the
    vectors alone (every row is checked by its digest when it is used): the first build of a
    process whose stored blob is stale (a page changed while the app was closed)."""
    try:
        got = json.loads((cachedir.at(root, MEMO)).read_text(encoding="utf-8"))
        data = got["memo"]
        if got["sum"] != hashlib.sha256(_memo_text(data).encode()).hexdigest():
            return
        same = not knn_only and got["key"] == memo["blob"]
        if same:
            nodes = memo["out"]["nodes"]
            has = np.frombuffer(base64.b64decode(nodes["embedded"]), "u1").astype(bool).tolist()
            keys = [i for i, h in zip(nodes["ids"], has, strict=True) if h]
        elif len(data["knn"]) < 5:
            return  # the older form needs the blob's ids
        else:
            keys = None
        knn = _knn_load(data["knn"], keys)
        if same:
            geometry, groups = _stored_geometry(data, memo["out"]["mesh"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        if not isinstance(e, FileNotFoundError):
            log.warning("brain memo unreadable, computing it again: %s", e)
        return
    if same:
        memo["geometry"], memo["groups"] = geometry, groups
    memo["knn"] = knn


def _stored_geometry(data: dict, mesh: list) -> tuple:
    """The lobe geometry and each lobe's groups as `_write_memo` stored them; the mesh is the
    blob's."""
    gkey, body, regs, centre, anchor, normal, area, color, vol = data["geometry"]
    sw = {b: (_arr(s, "<f8", -1, 3), _arr(w, "<f8", -1)) for b, (s, w) in body.items()}
    regions = {r: (b, j, *sw[b], _arr(q, "<f8", -1, 3)) for r, b, j, q in regs}
    geometry = (
        gkey,
        (
            regions,
            *(_arr(a, "<f8", -1, 3) for a in (centre, anchor, normal)),
            _arr(area, "<f8", -1),
            mesh,
            color,
            vol,
        ),
    )
    groups = {
        (i, bytes.fromhex(d)): None if g is None else _arr(g, "<i8", -1)
        for i, d, g in data["groups"]
    }
    return geometry, groups


def _memo_knn(root) -> tuple | None:
    """The nearest-page table MEMO holds (new form only), when the file is intact."""
    try:
        got = json.loads((cachedir.at(root, MEMO)).read_text(encoding="utf-8"))
        data = got["memo"]
        if (
            got["sum"] == hashlib.sha256(_memo_text(data).encode()).hexdigest()
            and len(data["knn"]) == 5
        ):
            return _knn_load(data["knn"])
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        pass
    return None


def _if_current(vault, key, *writes) -> bool:
    """Run `writes` only while the vector store's stamp is still `key`, checked under the vault
    lock a forget holds while it deletes vectors and sweeps the caches: a build or a pass that
    read the vectors before a forget must not write the forgotten page's id back. A vault that
    refuses writes (made by a newer Keepfold, or its format file unreadable) keeps no view cache:
    the next build draws it again."""
    try:
        with vault.lock():
            if semantic.stamp(vault.root) != key:
                return False
            for w in writes:
                w()
    except VaultError as e:
        log.warning("brain view cache not saved: %s", e)
        return False
    return True


_PART: dict = {}  # vault root -> (stamp, rows, the unfinished full search of the last tick)


def refresh(root, until: float) -> dict:
    """The night pass `brain`: bring MEMO's nearest-page table up to the vectors, so
    the app's next build after a restart patches it instead of searching every page against
    every page (minutes at 50,000 pages). A few changed pages are patched; a table that is
    missing or far behind is searched in full, a block of pages at a time, and a tick that runs
    out of time (`until`, a time.monotonic() deadline) goes on from its finished blocks at the
    next one. Counts only: `pages`, `left` (1: unfinished), `saved` (1: MEMO rewritten)."""
    from keepfold.vault import Vault

    key = semantic.stamp(root)
    if key is None:
        return {"pages": 0, "left": 0, "saved": 0}
    from keepfold import dashboard

    vault = Vault(root)
    shown = dashboard.open_ids(vault, datetime.now(UTC))  # a build's rows: no private, no hidden
    ids, unit = vectors._heads(root, key)
    norm = np.linalg.norm(unit, axis=1)
    ok = np.isfinite(norm) & (norm > 0) & np.array([str(i) in shown for i in ids], bool)
    unit[ok] /= norm[ok, None]
    keys, x = [str(i) for i, g in zip(ids, ok.tolist(), strict=True) if g], unit[ok]
    old = _memo_knn(root)
    memo = {"knn": old} if old is not None else {}
    k = max(bridges.N_NEAR, bridges.CSLS_K)
    sig = (key, len(keys))
    held = _PART.get(str(root))
    part = held[1] if held and held[0] == sig else {}
    got = neighbours._near(memo, keys, x, k, until=until, part=part)
    if got is None:
        _PART[str(root)] = (sig, part)
        return {"pages": len(keys), "left": 1, "saved": 0}
    _PART.pop(str(root), None)
    new, wrote = memo["knn"], False
    if new is not old:
        try:
            data = json.loads((cachedir.at(root, MEMO)).read_text(encoding="utf-8"))
            tag, body = data["key"], data["memo"]
            if data["sum"] != hashlib.sha256(_memo_text(body).encode()).hexdigest():
                raise ValueError("changed")
        except OSError, ValueError, KeyError, TypeError, AttributeError:
            tag, body = "", {}
        wrote = _if_current(
            vault, key, lambda: _put_memo(vault, tag, {**body, "knn": _knn_json(new)})
        )
    return {"pages": len(keys), "left": 0, "saved": int(wrote)}


def _now() -> str:
    """An `added` stamp: UTC to the millisecond, as JavaScript's toISOString writes it."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _recent(added: dict) -> dict:
    """The `added` stamps of the last ADDED_DAYS days, for the blob."""
    cut = (datetime.now(UTC) - timedelta(days=ADDED_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    return {i: v for i, v in added.items() if v >= cut}


def _day(s) -> int:
    """A date string's day number; 0 when it has none."""
    try:
        return date.fromisoformat(str(s)[:10]).toordinal()
    except ValueError:
        return 0


BORN0 = date(2000, 1, 1).toordinal() - 1  # `born` counts days from 2000-01-01 as 1; u2 holds it


def _born_days(raw) -> dict[str, int]:
    """The valid stamped `born` days of a layout's `born` map."""
    return (
        {i: v for i, v in raw.items() if type(v) is int and 1 <= v <= 65535}
        if isinstance(raw, dict)
        else {}
    )


def _event_names(ev: dict) -> list:
    """The pages an event names: its object, or those a payload lists (`note`, `concept`,
    `problem`, `resource`, `ids`, `pages`, `chats`)."""
    raw = ev.get("payload")
    pay = raw if isinstance(raw, dict) else {}
    names = [
        str(ev.get("object") or "").partition(":")[2],
        *(pay.get(k) for k in ("note", "concept", "problem", "resource")),
    ]
    for k in ("ids", "pages", "chats"):
        listed = pay.get(k)
        names += listed if isinstance(listed, list) else []
    return names


def _first_seen(vault, want: set[str]) -> dict[str, int]:
    """The day number of the first event naming each of `want`. One pass."""
    out: dict[str, int] = {}
    for ev in EventLog(vault).iter_events():  # in time order: a page's first sighting is its day
        day = _day(ev.get("day") or ev.get("ts"))
        for n in _event_names(ev):
            if day and isinstance(n, str) and n in want and n not in out:
                out[n] = day
        if len(out) == len(want):
            break
    return out


def _stamp_born(vault, pages: list[dict], had: dict[str, int]) -> dict[str, int]:
    """Each page's `born` day: the one stamped before, else the earliest of its date (a chat's
    start is its date), the first event naming it and its file's day. Never changes once stamped;
    a page that left the vault drops out."""
    born = {p["id"]: had[p["id"]] for p in pages if p["id"] in had}
    new = [p for p in pages if p["id"] not in born]
    seen = _first_seen(vault, {p["id"] for p in new}) if new else {}
    today = 0  # (found once, and only for a page with no day of its own)
    for p in new:
        days = [d for d in (_day(p.get("date")), seen.get(p["id"], 0), _day(p.get("updated"))) if d]
        if not days and not today:
            today = date.fromisoformat(local_day(datetime.now(UTC))).toordinal()
        born[p["id"]] = max(1, min(65535, min(days, default=today) - BORN0))
    return born
