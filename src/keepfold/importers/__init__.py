"""`keepfold import`: the importers for notes (an Obsidian vault, a Notion "Markdown & CSV"
export, any folder of .md/.txt), calendars (.ics) and the accountant's Tally and GST exports,
plus `detect`, which tells the CLI which importer an export needs (chat exports go to
`chats.import_export`, Google activity to `browse.takeout`).

The code lives in the submodules below. Callers and tests keep using `keepfold.importers.X`:
reading X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.importers` reaches the code that reads it.
"""

import os  # noqa: F401  tests patch importers.os.walk

from keepfold import chats, pkgforward  # noqa: F401  importers.chats is the chat importer's door

from . import (
    clients,
    detection,
    files,
    gst,
    guides,
    ics,
    indian_books,
    notes,
    plain_text,
    reporting,
    tally,
)

pkgforward.install(
    __name__,
    (
        clients,
        detection,
        files,
        gst,
        guides,
        ics,
        indian_books,
        notes,
        plain_text,
        reporting,
        tally,
    ),
)
