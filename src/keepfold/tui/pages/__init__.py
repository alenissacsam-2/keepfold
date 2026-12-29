"""The six tabs, in F-key order. Home is real; the others are stubs that later tasks replace by
putting their own `Page` here (same name, label and F-key), nothing else changes."""

from keepfold.tui.pages.base import Page, Stub
from keepfold.tui.pages.brain import Brain
from keepfold.tui.pages.home import Home
from keepfold.tui.pages.search import Search
from keepfold.tui.pages.settings import Settings
from keepfold.tui.pages.today import Today

PAGES: dict[str, Page] = {
    page.name: page
    for page in (
        Home(),
        Today(),
        Search(),
        Brain(),
        Stub("hub", "Hub", "F5", "page.hub"),
        Settings(),
    )
}
ORDER = list(PAGES)
F_KEYS = {page.fkey: page.name for page in PAGES.values()}
