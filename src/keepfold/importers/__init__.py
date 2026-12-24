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
