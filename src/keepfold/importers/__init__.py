"""`keepfold import`: the importers for notes (an Obsidian vault, a Notion "Markdown & CSV"
export, any folder of .md/.txt), calendars (.ics), spreadsheets (.csv, .tsv, .xlsx), WhatsApp
chats and the accountant's Tally and GST exports, plus `detect`, which tells the CLI which
importer an export needs (chat exports go to `chats.import_export`, Google activity to
`browse.takeout`).

The code lives in the submodules below. Callers and tests keep using `keepfold.importers.X`:
reading X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.importers` reaches the code that reads it.
"""

import os  # noqa: F401  tests patch importers.os.walk
from typing import TYPE_CHECKING

from keepfold import chats, pkgforward  # noqa: F401  importers.chats is the chat importer's door

from . import (
    citations,
    clients,
    cursor,
    detection,
    files,
    gst,
    guides,
    ics,
    indian_books,
    mbox,
    notes,
    plain_text,
    reporting,
    tabular,
    tally,
    transcript,
    whatsapp,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .citations import PAPER_LABELS, cited_ids, link_citations  # noqa: F401
    from .clients import client_dir, client_slug, import_clients  # noqa: F401
    from .cursor import CURSORS_FILE, UNCHANGED, Cursor  # noqa: F401
    from .detection import _GEMINI_HEAD, detect  # noqa: F401
    from .files import (  # noqa: F401
        MAX_BYTES,
        MAX_ENTRY,
        MAX_STREAM,
        MAX_TOTAL,
        NOTE_SUFFIXES,
        STREAM_CHUNK,
        _day,
        _files,
        _items,
        _read,
        _too_big,
        _walk,
        _zip_files,
        json_value,
        refuse_bomb,
        zip_bomb,
    )
    from .gst import MAX_ROWS, _gst_json, _gstr1, _gstr3b, _need_gstin, _period, _tax, gst_sources  # noqa: F401
    from .guides import GUIDES, LABELS, SOURCES  # noqa: F401
    from .ics import _ESC, _events, _text, _when, calendar_source, import_calendar  # noqa: F401
    from .indian_books import _B36, _GSTIN, _dec, _inr, _num, valid_gstin  # noqa: F401
    from .mbox import MboxScan  # noqa: F401
    from .notes import (  # noqa: F401
        _FRONT,
        _NOTION_ID,
        _aliases,
        _clean,
        _is_note,
        _is_private,
        _summary,
        import_notes,
        note_item,
        notes_source,
    )
    from .plain_text import _EMAIL, _plain  # noqa: F401
    from .reporting import REPORT, _tier, report_line  # noqa: F401
    from .tabular import SHEET_SKIPS, SHEET_SUFFIXES, is_sheet, sheets_source  # noqa: F401
    from .tally import (  # noqa: F401
        _XML_BAD,
        _XML_CTRL,
        _XML_DECL,
        _bal,
        _open_bills,
        _tally_company,
        _tally_day,
        _tally_ledgers,
        _tally_source,
        _tally_vouchers,
        _tally_xml,
        _text_of,
        tally_sources,
    )
    from .transcript import TRANSCRIPT_SUFFIXES, clean, is_transcript  # noqa: F401
    from .whatsapp import STAGE_MAX, ChatSource, is_whatsapp, stage, whatsapp_source  # noqa: F401

pkgforward.install(
    __name__,
    (
        citations,
        clients,
        cursor,
        detection,
        files,
        gst,
        guides,
        ics,
        indian_books,
        mbox,
        notes,
        plain_text,
        reporting,
        tabular,
        tally,
        transcript,
        whatsapp,
    ),
)
