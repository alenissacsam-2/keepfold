"""Tally XML exports as one `sources.Source` per client: a page per ledger and, per month
with vouchers, a page of counts, totals and open bills. DTDs and entities are refused before
parsing.
"""

from __future__ import annotations

import codecs
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from keepfold import sources
from keepfold.vault import VaultError

from .clients import client_slug
from .files import _day, _files
from .indian_books import _dec, _inr, valid_gstin
from .plain_text import _plain

__all__ = [
    "_XML_BAD",
    "_XML_DECL",
    "_XML_CTRL",
    "_tally_xml",
    "_text_of",
    "_tally_day",
    "_tally_company",
    "_tally_ledgers",
    "_tally_vouchers",
    "_open_bills",
    "_bal",
    "tally_sources",
    "_tally_source",
]


_XML_BAD = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)


_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>")


# Tally writes some control characters as character references, which XML 1.0 forbids
_XML_CTRL = re.compile(r"&#(?:[0-8]|1[12]|1[4-9]|2\d|3[01]|x[0-8]|x[bBcC]|x1[0-9a-fA-F]);")


def _tally_xml(read):
    """The export's root element. DTDs and entities are refused before parsing, so there is
    nothing to expand. Tally's own files are often UTF-16."""
    raw = read()
    text = (
        raw.decode("utf-16")
        if raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
        else raw.decode("utf-8-sig", errors="replace")
    )
    if _XML_BAD.search(text):
        raise VaultError(
            "invalid_argument",
            "The XML holds a DTD or entity declaration, which "
            "Keepfold never reads. A Tally export has neither.",
        )
    try:
        return ET.fromstring(_XML_CTRL.sub("", _XML_DECL.sub("", text, 1)))
    except ET.ParseError:
        raise VaultError("invalid_argument", "That is not readable XML.") from None


def _text_of(el, tag: str) -> str:
    c = el.find(tag)
    return (c.text or "").strip() if c is not None else ""


def _tally_day(s: str) -> str | None:
    try:
        return datetime.strptime(s.strip()[:8], "%Y%m%d").date().isoformat()
    except ValueError:
        return None


def _tally_company(root) -> str:
    return _plain(
        next((e.text for e in root.iter("SVCURRENTCOMPANY") if e.text and e.text.strip()), ""), 120
    )


def _tally_ledgers(root) -> tuple[list[dict], int]:
    """(ledgers, bad GSTINs): one dict per LEDGER master."""
    out, bad = [], 0
    for el in root.iter("LEDGER"):
        name = _plain(
            el.get("NAME")
            or _text_of(el, "NAME")
            or _text_of(el, "LANGUAGENAME.LIST/NAME.LIST/NAME"),
            120,
        )
        if not name:
            continue
        gst = (
            _text_of(el, "PARTYGSTIN")
            or _text_of(el, "GSTIN")
            or _text_of(el, "LEDGSTREGDETAILS.LIST/GSTIN")
        )
        if gst and not valid_gstin(gst.upper()):
            bad += 1
            continue
        out.append(
            {
                "name": name,
                "group": _plain(_text_of(el, "PARENT"), 120),
                "gstin": gst.upper(),
                "open": _dec(_text_of(el, "OPENINGBALANCE")),
                "close": _dec(_text_of(el, "CLOSINGBALANCE")),
            }
        )
    return out, bad


def _bill_rows(entry) -> list[tuple]:
    """(name, kind, amount, credit days) of each bill allocation of a ledger entry."""
    bills = []
    for b in entry.findall("BILLALLOCATIONS.LIST"):
        n = re.match(r"\d+", _text_of(b, "BILLCREDITPERIOD"))
        if (ba := _dec(_text_of(b, "AMOUNT"))) is not None:
            bills.append(
                (
                    _plain(_text_of(b, "NAME"), 80),
                    _text_of(b, "BILLTYPE").lower(),
                    abs(ba),
                    int(n[0]) if n else 0,
                )
            )
    return bills


def _party_entries(voucher, party: str) -> tuple[Decimal | None, list[tuple]]:
    """The party's amount in a voucher (None when it has none) and the party's bills."""
    amt, bills = None, []
    for ent in (
        e for tag in ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST") for e in voucher.findall(tag)
    ):
        a = _dec(_text_of(ent, "AMOUNT"))
        if _plain(_text_of(ent, "LEDGERNAME"), 120) != party or a is None:
            continue
        amt = abs(a) if amt is None else amt + abs(a)
        bills += _bill_rows(ent)
    return amt, bills


def _tally_vouchers(root) -> list[dict]:
    """One dict per VOUCHER: day, type, party, the party's amount and its bills (name, kind,
    amount, credit days)."""
    out = []
    for el in root.iter("VOUCHER"):
        day = _tally_day(_text_of(el, "DATE"))
        party = _plain(_text_of(el, "PARTYLEDGERNAME"), 120)
        if not (day and party):
            continue
        amt, bills = _party_entries(el, party)
        out.append(
            {
                "day": day,
                "type": _plain(_text_of(el, "VOUCHERTYPENAME") or el.get("VCHTYPE"), 60)
                or "Voucher",
                "party": party,
                "amt": amt,
                "bills": bills,
            }
        )
    return out


def _open_bills(vs: list[dict], asof: str) -> dict[str, list[tuple]]:
    """party -> [(bill, remaining, due day, overdue)]: `New Ref` bills less what `Agst Ref`
    bills settle. Overdue is counted against the export's latest voucher day, not today, so a
    re-import of the same file writes the same page."""
    new: dict[tuple, tuple] = {}
    paid: dict[tuple, Decimal] = {}
    for v in vs:
        for name, kind, a, days in v["bills"]:
            if kind == "new ref":
                due = (date.fromisoformat(v["day"]) + timedelta(days=days)).isoformat()
                new[v["party"], name] = (new.get((v["party"], name), (0, due))[0] + a, due)
            elif kind == "agst ref":
                paid[v["party"], name] = paid.get((v["party"], name), 0) + a
    out: dict[str, list] = {}
    for (party, name), (a, due) in new.items():
        if (left := a - paid.get((party, name), 0)) > 0:
            out.setdefault(party, []).append((name, left, due, due < asof))
    return out


def _bal(d) -> str:
    return _inr(d) if d is not None else "not in the export"


def tally_sources(
    path: Path, client: str | None = None, files: list | None = None
) -> dict[str, sources.Source]:
    """Tally XML exports (Export > XML: ENVELOPE/BODY/IMPORTDATA/REQUESTDATA/TALLYMESSAGE) as one
    `sources.Source` per client, the company in SVCURRENTCOMPANY (or `client`, to name it). Per
    ledger: one page (group, GSTIN, opening and closing balance) and, per month with vouchers,
    one page of counts and totals per voucher type and the open bills (overdue ones marked). A
    ledger with a malformed GSTIN is skipped and counted. The result maps a client slug to its
    Source."""
    files = _files(path) if files is None else files
    runs: dict[str, list] = {}
    for name, _, mtime, read in files:
        if not name.lower().endswith(".xml"):
            continue
        root = _tally_xml(read)
        company = client or _tally_company(root)
        if not company:
            raise VaultError(
                "invalid_argument",
                "The export names no company (SVCURRENTCOMPANY); pass --client NAME.",
            )
        runs.setdefault(client_slug(company), []).append((company, name, mtime, root))
    if not runs:
        raise VaultError("invalid_argument", f"Found no Tally .xml export in {Path(path).name}.")
    return {slug: _tally_source(slug, rs) for slug, rs in runs.items()}


def _ledger_items(
    ledgers: list[dict], bills: dict, asof: str, *, slug: str, company: str, fname: str
):
    """One Item per ledger: its group, GSTIN, balances and open bills."""
    for lg in ledgers:
        n = lg["name"]
        lines = [
            f"Client: {company}",
            f"Ledger: {n}",
            f"Group: {lg['group'] or 'none'}",
            f"GSTIN: {lg['gstin'] or 'none'}",
            f"Opening balance: {_bal(lg['open'])}",
            f"Closing balance: {_bal(lg['close'])}",
        ]
        for b, left, due, over in bills.get(n, []):
            lines.append(
                f"Open bill {b}: {_inr(left)} due {due}"
                f"{' (overdue at ' + asof + ')' if over else ''}"
            )
        yield sources.Item(
            f"Ledger {n}", asof, "\n".join(lines), fname, key=f"tally:{slug}:ledger:{n.lower()}"
        )


def _voucher_items(vouchers: list[dict], *, slug: str, company: str, fname: str):
    """One Item per party and month: voucher counts and totals per voucher type."""
    months: dict[tuple, list] = {}
    for v in vouchers:
        months.setdefault((v["party"], v["day"][:7]), []).append(v)
    for (party, month), group in sorted(months.items()):
        by: dict[str, list] = {}
        for v in group:
            by.setdefault(v["type"], []).append(v)
        lines = [f"Client: {company}", f"Ledger: {party}", f"Month: {month}"] + [
            f"{t}: {len(g)} voucher{'s' * (len(g) != 1)}, total "
            f"{_inr(sum((v['amt'] or 0 for v in g), Decimal(0)))}"
            for t, g in sorted(by.items())
        ]
        yield sources.Item(
            f"Vouchers {party} {month}",
            f"{month}-01",
            "\n".join(lines),
            fname,
            key=f"tally:{slug}:vouchers:{party.lower()}:{month}",
        )


def _tally_source(slug: str, rs: list) -> sources.Source:
    def items():
        for company, fname, mtime, root in rs:
            ledgers, bad = _tally_ledgers(root)
            vs = _tally_vouchers(root)
            asof = max((v["day"] for v in vs), default=_day(mtime))
            for _ in range(bad):
                yield "invalid GSTIN"
            where = {"slug": slug, "company": company, "fname": fname}
            yield from _ledger_items(ledgers, _open_bills(vs, asof), asof, **where)
            yield from _voucher_items(vs, **where)

    return sources.Source(
        "tally",
        "Tally",
        "file",
        items,
        prefix="tally",
        updates=True,
        default_tier=sources.Audience.LOCAL,
        skips=("invalid GSTIN",),
    )
