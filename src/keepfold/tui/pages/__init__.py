"""The six tabs, in F-key order (the tab bar, F1-F6 and Ctrl+arrows follow this order)."""

from keepfold.tui.pages.base import Page
from keepfold.tui.pages.brain import Brain
from keepfold.tui.pages.home import Home
from keepfold.tui.pages.hub import Hub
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
        Hub(),
        Settings(),
    )
}
ORDER = list(PAGES)
F_KEYS = {page.fkey: page.name for page in PAGES.values()}
