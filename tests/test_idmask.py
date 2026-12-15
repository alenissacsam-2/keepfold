"""ID numbers hidden from cloud AI apps (keepfold.idmask). Every Aadhaar number here is made up
by the Verhoeff algorithm below; the cards are the networks' published test numbers."""

import json

import anyio
import pytest
from conftest import run
from mcp import Client

from keepfold import idmask, packs, prime_hook, taint
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 7, 6, 8, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]
INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def with_check(base: str) -> str:
    """`base` plus its Verhoeff check digit."""
    c = 0
    for i, ch in enumerate(reversed(base)):
        c = D[c][P[(i + 1) % 8][int(ch)]]
    return base + str(INV[c])


AADHAAR = with_check("23456789012")
BAD = AADHAAR[:-1] + str((int(AADHAAR[-1]) + 1) % 10)  # fails Verhoeff
NOTE = f"[Aadhaar ending {AADHAAR[-4:]}, hidden from cloud apps]"
PAN = "[PAN hidden from cloud apps]"
PASSPORT = "[passport number hidden from cloud apps]"


def spaced(n: str, sep: str = " ") -> str:
    return sep.join(n[i : i + 4] for i in range(0, len(n), 4))


def test_generator_matches_the_module():
    assert idmask.verhoeff(AADHAAR) and not idmask.verhoeff(BAD)
    assert idmask.verhoeff(with_check("98765432109"))


@pytest.mark.parametrize("text", [AADHAAR, spaced(AADHAAR), spaced(AADHAAR, "-")])
def test_aadhaar_plain_and_grouped(text):
    assert idmask.mask(f"Aadhaar: {text}.") == f"Aadhaar: {NOTE}."


def test_aadhaar_in_hindi_and_malayalam():
    assert idmask.mask(f"मेरा आधार नंबर {spaced(AADHAAR)} है") == f"मेरा आधार नंबर {NOTE} है"
    assert idmask.mask(f"എന്റെ ആധാർ നമ്പർ {AADHAAR} ആണ്") == f"എന്റെ ആധാർ നമ്പർ {NOTE} ആണ്"


@pytest.mark.parametrize(
    "text",
    [
        BAD,
        spaced(BAD),  # fails Verhoeff
        with_check("13456789012"),
        with_check("03456789012"),  # first digit 0 or 1
        "9" + AADHAAR,
        AADHAAR + "7",
        "1234 " + spaced(AADHAAR),  # inside a longer run
        spaced(AADHAAR) + " 5678",
    ],
)
def test_aadhaar_left_alone(text):
    # a longer run is no Aadhaar (13 to 19 digits may still be a card, by Luhn)
    assert "Aadhaar" not in idmask.mask(f"x {text} y", ("aadhaar",))
    assert idmask.mask(f"x {text} y", ("aadhaar",)) == f"x {text} y"


def test_pan():
    assert idmask.mask("PAN ABCPE1234F") == f"PAN {PAN}"
    assert idmask.mask("पैन: ABCPE1234F है") == f"पैन: {PAN} है"
    for text in ("ABCXE1234F", "abcpe1234f", "XABCPE1234F", "ABCPE1234FX", "ABCPE12345F"):
        assert idmask.mask(f"code {text}") == f"code {text}"


def test_passport_needs_the_word_before_it():
    assert idmask.mask("Passport no: K1234567") == f"Passport no: {PASSPORT}"
    assert idmask.mask("PASSPORT K1234567") == f"PASSPORT {PASSPORT}"
    assert idmask.mask("मेरा पासपोर्ट नंबर K1234567 है") == f"मेरा पासपोर्ट नंबर {PASSPORT} है"
    assert idmask.mask("എന്റെ പാസ്പോർട്ട് നമ്പർ K1234567") == f"എന്റെ പാസ്പോർട്ട് നമ്പർ {PASSPORT}"
    for text in (
        "Order K1234567 shipped",
        "passport" + " filler words" * 4 + " K1234567",  # over 40 characters away
        "passport Q1234567",
        "passport K0234567",
        "passport K1234560",
    ):
        assert idmask.mask(text) == text


@pytest.mark.parametrize(
    "card,end",
    [
        ("4111 1111 1111 1111", "1111"),
        ("5500 0000 0000 0004", "0004"),
        ("4111111111111111", "1111"),
        ("5500-0000-0000-0004", "0004"),
        ("3782 822463 10005", "0005"),
    ],
)
def test_cards(card, end):
    assert (
        idmask.mask(f"card {card} expires")
        == f"card [card ending {end}, hidden from cloud apps] expires"
    )


@pytest.mark.parametrize(
    "text",
    [
        "4111 1111 1111 1112",  # fails Luhn
        "41111111111111111111111",  # longer than 19 digits
        "call +91 98765 43210",
        "9876543210",
        "+919876543210",
        "+91-98765-43210",
        "2026-12-03",
        "03/12/2026",
        "2026-12-03T10:00:00Z",
        "in 2024 and 2025",
        "₹1,20,000",
        "Rs. 45000.50",
        "$12,345,678.90",
        "01J" + AADHAAR + "ABCDEFGHJKM",  # a ULID
        "01JE5ZK3X0Y8RQ2T7M4N6P9B1C",
        "123e4567-e89b-12d3-a456-" + AADHAAR,  # a UUID whose last group is 12 digits
        "550e8400-e29b-41d4-a716-446655440000",
    ],
)
def test_left_untouched(text):
    assert idmask.mask(text) == text


def test_fast_path_and_types():
    s = "a 123 b"
    assert idmask.mask(s) is s
    text = f"{AADHAAR} ABCPE1234F 4111 1111 1111 1111"
    assert idmask.mask(text, ()) == text
    assert idmask.mask(text, ("pan",)) == f"{AADHAAR} {PAN} 4111 1111 1111 1111"
    once = idmask.mask(text)
    assert once == f"{NOTE} {PAN} [card ending 1111, hidden from cloud apps]"
    assert idmask.mask(once) == once


def test_mask_obj_copies():
    src = {AADHAAR: [AADHAAR, ("x", AADHAAR)], "n": 5, "none": None, "ok": True}
    before = json.dumps(src, sort_keys=True, default=list)
    got = idmask.mask_obj(src)
    assert got == {AADHAAR: [NOTE, ("x", NOTE)], "n": 5, "none": None, "ok": True}
    assert json.dumps(src, sort_keys=True, default=list) == before  # input unchanged


def test_active_reads_the_switch():
    assert idmask.active({}) == idmask.TYPES
    assert idmask.active({"privacy": "bad"}) == idmask.TYPES
    assert idmask.active({"privacy": {"hide_ids": False}}) == ()
    assert idmask.active({"privacy": {"hide_id_types": ["PAN", "card", "nope"]}}) == ("pan", "card")
    assert idmask.active() == idmask.TYPES  # the temp home has no config: on by default


def page(root):
    p = root / "concepts/two-pointers.md"
    p.write_text(
        p.read_text(encoding="utf-8") + f"\nMy Aadhaar is {spaced(AADHAAR)}.\n", encoding="utf-8"
    )


def read_text(out) -> str:
    return json.dumps(out, ensure_ascii=False)


def test_mcp_read_is_masked(root):
    page(root)

    async def body(call):
        out = read_text(await call("keepfold_read", {"id": "two-pointers"}))
        assert NOTE in out and spaced(AADHAAR) not in out

    run(root, body)
    assert spaced(AADHAAR) in (root / "concepts/two-pointers.md").read_text(encoding="utf-8")


def private_read(root) -> str:
    server = build_server(Vault(root), private=True)
    got = {}

    async def main():
        async with Client(server) as client:
            r = await client.call_tool("keepfold_read", {"id": "two-pointers"})
            got["out"] = read_text(r.structured_content)

    anyio.run(main)
    return got["out"]


def test_mcp_private_is_not_masked(root):
    page(root)
    out = private_read(root)
    assert spaced(AADHAAR) in out and NOTE not in out


def test_mcp_switch_off_is_not_masked(root):
    page(root)
    taint.write_config({"privacy": {"hide_ids": False}})

    async def body(call):
        out = read_text(await call("keepfold_read", {"id": "two-pointers"}))
        assert spaced(AADHAAR) in out and NOTE not in out

    run(root, body)


def prefs(root):
    (root / "me/preferences.md").write_text(
        "# Preferences\n\n## Learning\n"
        f"- DBMS: tables first, then SQL; my Aadhaar {spaced(AADHAAR)} is on the form.\n",
        encoding="utf-8",
    )


def hook(root, monkeypatch, sid):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    raw = json.dumps(
        {
            "session_id": sid,
            "cwd": str(root.parent),
            "prompt": "Revise DBMS normalisation",
            "hook_event_name": "UserPromptSubmit",
        }
    )
    return json.loads(prime_hook.run(raw))["hookSpecificOutput"]["additionalContext"]


def test_prime_hook_is_masked(root, monkeypatch):
    prefs(root)
    out = hook(root, monkeypatch, "s-one")
    assert NOTE in out and spaced(AADHAAR) not in out
    taint.write_config({"privacy": {"hide_ids": False}})
    out = hook(root, monkeypatch, "s-two")
    assert spaced(AADHAAR) in out and NOTE not in out


def test_pack_is_masked_before_the_cut(root):
    prefs(root)
    got = packs.pack(Vault(root), "general")
    assert NOTE in got and spaced(AADHAAR) not in got and len(got) <= packs.SIZES[0]
    assert spaced(AADHAAR) in packs.sized(Vault(root), "general", hide=())[packs.SIZES[0]]


def test_a_time_stamp_is_never_a_card_but_real_cards_still_are():
    stamp = next(s for s in (f"2026120314{i:04d}" for i in range(10000)) if idmask.luhn(s))
    assert idmask.mask(f"stamp {stamp}") == f"stamp {stamp}"
    assert "4111111111111111" not in idmask.mask("card 4111111111111111")
    rupay = next(s for s in (f"6070000000000{i:03d}" for i in range(1000)) if idmask.luhn(s))
    assert rupay not in idmask.mask(f"card {rupay}")
