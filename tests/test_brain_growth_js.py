"""The growth moment's rules in brain3d.js (`KeepfoldBrain.GROWTH`), run under node: which pages
count as new against the viewer's `seenAt`, a storage that fails, hidden pages never counted,
the label text. The moment itself and Today are driven in a real browser by
test_web_dash_brain.py. Skipped without node."""

import json
import shutil
import subprocess
from datetime import date, timedelta

import pytest

from keepfold import dashboard

BRAIN_JS = dashboard.ASSETS / "brain3d.js"

HARNESS = r"""
globalThis.window = globalThis;
require(process.argv[2]);
const G = window.KeepfoldBrain.GROWTH, out = {};
const added = { a: '2026-11-20T09:00:00.000Z', b: '2026-11-20T10:00:00.000Z',
  c: '2026-11-20T11:00:00.000Z', d: 7 };
out.first = G.pending(added, null, null, 'NOW');
out.none = G.pending({}, null, null, '2026-11-20T08:00:00.000Z');
out.after = G.pending(added, '2026-11-20T09:00:00.000Z');
out.all = G.pending(added, '2026-11-19T00:00:00.000Z');
out.seenAll = G.pending(added, '2026-11-20T11:00:00.000Z', null, 'NOW');
out.hidden = G.pending(added, '2026-11-19T00:00:00.000Z', (id) => id !== 'b');
const broken = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('full'); } };
out.readBroken = G.read(broken, 'k');
G.write(broken, 'k', 'v');  // must not throw
const mem = new Map();
const ok = { getItem: (k) => (mem.has(k) ? mem.get(k) : null), setItem: (k, v) => mem.set(k, v) };
out.readEmpty = G.read(ok, 'k');
G.write(ok, 'k', 'x1');
out.readBack = G.read(ok, 'k');
out.readNull = G.read(null, 'k');
const lobe = (k, n, title) => ({ k, n, title });
out.one = G.labels([lobe(4, 2, 'Graphs')]);
out.three = G.labels([lobe(1, 1, 'A'), lobe(2, 3, 'B'), lobe(0, 1, 'C')]);
out.many = G.labels([lobe(1, 1, 'A'), lobe(2, 3, 'B'), lobe(3, 1, 'C'), lobe(4, 1200, 'D')]);
out.since = G.since(added, Date.parse('2026-11-20T10:00:00.000Z'), new Set(['c']));
// G2: a lobe's pull toward its centre
out.s = [0, 1, 1000, 125, 500, 60].map((n) => G.scale(n, 1000));
out.sBad = [G.scale(5, 0), G.scale(NaN, 10), G.scale(-1, 10), G.scale(20, 10)];
// lobe 0: 2025-01 x2, 2025-06; lobe 1: 2026-03 x4; lobe 2: undated; the last page has no lobe
const lobeOf = [0, 0, 0, 1, 1, 1, 1, 2, 2, 65535];
const months = ['2025-01', '2025-01', '2025-06', '2026-03', '2026-03', '2026-03', '2026-03',
  '', '', '2025-01'];
out.before = Array.from(G.scales(lobeOf, months, '2024-12', 3));  // none born: only undated pages
out.jan = Array.from(G.scales(lobeOf, months, '2025-01', 3));
out.grown = Array.from(G.scales(lobeOf, months, '2026-03', 3));
out.rise = [];  // a lobe's scale never falls as the scrub moves on
for (const m of ['2025-01', '2025-06', '2026-03']) out.rise.push(G.scales(lobeOf, months, m, 3)[0]);
// G1: the birth day every reader of the replay shares (the brain, the scrubber's months and bars)
const born = Buffer.from(new Uint16Array([1, 0, 9000]).buffer).toString('base64');
out.days = G.days({ ids: ['a', 'b', 'c', 'd'], born });  // 'd' is past the stamps
out.noDays = [G.days({ ids: ['a'] }), G.days(null)];
const pg = { date: '2025-06-02', updated: '2026-11-29' };
out.birth = [G.birth(pg, '2024-01-05'), G.birth(pg, ''),
  G.birth({ updated: '2026-11-29' }, undefined), G.birth({}, undefined),
  G.birth({ born: '2023-02-03', ...pg }, '2024-01-05')];
console.log(JSON.stringify(out));
"""


def test_growth_rules(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    (tmp_path / "h.cjs").write_text(HARNESS, encoding="utf-8")
    r = subprocess.run(
        [node, str(tmp_path / "h.cjs"), str(BRAIN_JS)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    # nothing seen yet: nothing plays, the newest stamp is remembered (or now, with no stamps)
    assert o["first"] == {"ids": [], "newest": "2026-11-20T11:00:00.000Z"}
    assert o["none"] == {"ids": [], "newest": "2026-11-20T08:00:00.000Z"}
    # newer than seenAt, oldest first; a bad stamp never counts
    assert o["after"] == {"ids": ["b", "c"], "newest": "2026-11-20T11:00:00.000Z"}
    assert o["all"]["ids"] == ["a", "b", "c"]
    assert o["seenAll"] == {"ids": [], "newest": "2026-11-20T11:00:00.000Z"}
    # a page this view hides is never counted, though seenAt moves past it
    assert o["hidden"] == {"ids": ["a", "c"], "newest": "2026-11-20T11:00:00.000Z"}
    # storage that throws or is missing reads as nothing and writes without an error
    assert o["readBroken"] is None and o["readEmpty"] is None and o["readNull"] is None
    assert o["readBack"] == "x1"
    # labels: one per lobe up to 3, most first; more lobes: one count of places
    assert o["one"] == [{"k": 4, "text": "+2 · Graphs"}]
    assert [x["text"] for x in o["three"]] == ["+3 · B", "+1 · C", "+1 · A"]  # ties: lobe order
    assert o["many"] == [{"k": -1, "text": "+1,205 in 4 places"}]
    assert o["since"] == ["b"]  # today's faint glow: from midnight, less the pages chosen
    # G2: s = max(0.2, (shown/total)^(1/3)); 0 for a lobe with nothing shown (absent), 1 with all
    assert o["s"][:3] == [0, 0.2, 1]  # none, the floor under 1 page of 1000, all
    assert o["s"][3] == pytest.approx(0.5) and o["s"][4] == pytest.approx(0.5 ** (1 / 3))
    assert o["s"][5] == pytest.approx(0.06 ** (1 / 3))
    assert o["sBad"] == [0, 0, 0, 1]  # no total, a bad count, never past 1
    # a lobe is absent until its first page is born (undated pages are always there), then grows
    assert o["before"] == [0, 0, 1]
    assert o["jan"] == pytest.approx([(2 / 3) ** (1 / 3), 0, 1])  # lobe 1 still has none
    assert o["grown"] == [1, 1, 1]  # the page without a lobe counts nowhere
    assert o["rise"] == sorted(o["rise"]) and o["rise"][-1] == 1
    # G1: a stamp counts days from 2000-01-01 as 1; 0 or none is no stamp; then date, then updated
    late = (date(2000, 1, 1) + timedelta(days=8999)).isoformat()
    assert o["days"] == ["2000-01-01", "", late, ""]
    assert o["noDays"] == [[""], []]
    assert o["birth"] == ["2024-01-05", "2025-06-02", "2026-11-29", "", "2023-02-03"]
