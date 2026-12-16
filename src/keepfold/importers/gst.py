"""GST return JSON (GSTR-1 and GSTR-3B) as one `sources.Source` per client: a page per return
period. A bad GSTIN anywhere refuses the file.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from functools import partial
from pathlib import Path

from keepfold import sources
from keepfold.vault import VaultError

from .clients import client_slug
from .files import _files
from .indian_books import _inr, _num, valid_gstin
from .plain_text import _plain

__all__ = [
    "MAX_ROWS",
    "_gst_json",
    "_period",
    "_need_gstin",
    "_tax",
    "_gstr1",
    "_gstr3b",
    "gst_sources",
]


MAX_ROWS = 200  # rows of one list (HSN, counterparties) on one page


def _gst_json(read) -> dict:
    try:
        d = json.loads(read().decode("utf-8-sig"), parse_float=Decimal, parse_int=Decimal)
    except ValueError, UnicodeDecodeError:
        raise VaultError("invalid_argument", "That is not readable JSON.") from None
    return d if isinstance(d, dict) else {}


def _period(p) -> str | None:
    return (
        f"{p[2:]}-{p[:2]}"
        if isinstance(p, str) and re.fullmatch(r"(0[1-9]|1[0-2])\d{4}", p)
        else None
    )


def _need_gstin(g, where: str) -> str:
    g = g.upper() if isinstance(g, str) else ""
    if not valid_gstin(g):
        raise VaultError(
            "invalid_argument",
            f"The GSTIN of {where} is not a valid GSTIN "
            "(15 characters, state code, PAN, check character).",
        )
    return g


def _tax(d: dict) -> list[Decimal]:
    return [_num(d.get(k)) for k in ("iamt", "camt", "samt", "csamt")]


def _b2b_counterparties(d: dict) -> tuple[int, Decimal, Decimal, Decimal, list[str]]:
    """(invoices, taxable value, tax, invoice value, one line per counterparty) of the B2B
    section."""
    inv, taxable, tax, val = 0, Decimal(0), Decimal(0), Decimal(0)
    cps = []
    for i, cp in enumerate(d.get("b2b") or []):
        ctin = _need_gstin(cp.get("ctin"), f"b2b counterparty {i + 1}")
        n, v = 0, Decimal(0)
        for iv in cp.get("inv") or []:
            n += 1
            v += _num(iv.get("val"))
            for it in iv.get("itms") or []:
                det = it.get("itm_det") or {}
                taxable += _num(det.get("txval"))
                tax += sum(_tax(det), Decimal(0))
        inv, val = inv + n, val + v
        name = _plain(cp.get("cname") or cp.get("trdnm") or cp.get("lglnm"), 80)
        cps.append(
            f"{ctin} {name or '(name not in the return)'}: {n} invoice{'s' * (n != 1)}, {_inr(v)}"
        )
    return inv, taxable, tax, val, cps


def _hsn_lines(d: dict) -> list[str]:
    hsn = [h for h in (d.get("hsn") or {}).get("data") or [] if isinstance(h, dict)]
    if not hsn:
        return ["", "HSN summary: none"]
    return ["", "HSN summary:"] + [
        f"- {_plain(h.get('hsn_sc'), 12)} {_plain(h.get('desc'), 60)}: qty "
        f"{_num(h.get('qty'))}, "
        f"taxable {_inr(_num(h.get('txval')))}, tax {_inr(sum(_tax(h), Decimal(0)))}"
        for h in hsn[:MAX_ROWS]
    ]


def _gstr1(d: dict, gstin: str, per: str) -> str:
    inv, taxable, tax, val, cps = _b2b_counterparties(d)
    lines = [
        f"Client GSTIN: {gstin}",
        f"Return: GSTR-1, period {per}",
        f"B2B invoices: {inv}",
        f"B2B taxable value: {_inr(taxable)}",
        f"B2B tax: {_inr(tax)}",
        f"B2B invoice value: {_inr(val)}",
        "",
        "Counterparties:",
    ]
    lines += [f"- {c}" for c in cps[:MAX_ROWS]] or ["- none"]
    return "\n".join(lines + _hsn_lines(d))


def _gstr3b(d: dict, gstin: str, per: str) -> str:
    out = (d.get("sup_details") or {}).get("osup_det") or {}
    itc = (d.get("itc_elg") or {}).get("itc_net") or {}
    lines = [
        f"Client GSTIN: {gstin}",
        f"Return: GSTR-3B, period {per}",
        f"Outward taxable value: {_inr(_num(out.get('txval')))}",
    ]
    for h, o, c in zip(
        ("Integrated", "Central", "State/UT", "Cess"), _tax(out), _tax(itc), strict=True
    ):
        lines.append(f"{h} tax: outward {_inr(o)}, ITC {_inr(c)}, payable {_inr(o - c)}")
    return "\n".join(lines)


def _return_item(d: dict, name: str, client: str | None) -> tuple[str, sources.Item] | None:
    """(client slug, the return's Item) for a GST return JSON, or None when it is another file."""
    if not ("b2b" in d or "hsn" in d or "sup_details" in d):
        return None
    gstin = _need_gstin(d.get("gstin"), "the return")
    per = _period(d.get("ret_period") or d.get("fp"))
    if per is None:
        raise VaultError(
            "invalid_argument", "The return has no period (fp or ret_period as MMYYYY)."
        )
    kind = "GSTR-3B" if "sup_details" in d else "GSTR-1"
    text = (_gstr3b if kind == "GSTR-3B" else _gstr1)(d, gstin, per)
    item = sources.Item(
        f"{kind} {per} {gstin}", f"{per}-01", text, name, key=f"gst:{gstin}:{kind}:{per}"
    )
    return client_slug(client or gstin), item


def gst_sources(
    path: Path, client: str | None = None, files: list | None = None
) -> dict[str, sources.Source]:
    """GST return JSON (portal or offline tool) as one `sources.Source` per client, keyed by the
    return's GSTIN (or `client`, to name it): one page per return period, GSTR-1 (B2B totals,
    counterparties by GSTIN and name, HSN summary) or GSTR-3B (tax liability: outward tax, net
    ITC, payable). A bad GSTIN anywhere refuses the file. Amounts are Decimals."""
    files = _files(path) if files is None else files
    runs: dict[str, list] = {}
    for name, _, _, read in files:
        if not name.lower().endswith(".json"):
            continue
        if got := _return_item(_gst_json(read), name, client):
            runs.setdefault(got[0], []).append(got[1])
    if not runs:
        raise VaultError(
            "invalid_argument", f"Found no GSTR-1 or GSTR-3B JSON in {Path(path).name}."
        )
    return {
        slug: sources.Source(
            "gst",
            "GST return",
            "file",
            partial(iter, its),
            prefix="gst",
            updates=True,
            default_tier=sources.Audience.LOCAL,
        )
        for slug, its in runs.items()
    }
