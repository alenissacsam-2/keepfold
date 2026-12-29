"""What a page is: the protocol the registry in `pages/__init__.py` holds and the chrome draws.

A page names itself (`name`, `label`, `fkey`) and implements:
- `head(shell, now)`: the (title, summary) of the page title row, or None for a page that
  draws its own greeting (Home);
- `hints(shell)`: [(key, label)] shown on the right of the title row;
- `placeholder(shell)`: the input box's empty text;
- `tick(shell, now)`: called every loop pass while the page is showing (a debounce lives here);
  it only starts work through `shell.spawner`, never reads a disk or the network itself;
- `enter(shell, now)`: called when the page is opened (optional);
- `keys(shell, key, now)`: True when the page used the key (checked before the input box
  edits it, never while a slash command is being typed);
- `draw(canvas, shell, grid, now)`: its content, top-aligned inside `grid`.
`shell` is the `state.Shell` the loop drives; a page reads it and never writes the terminal.
"""

from __future__ import annotations

from keepfold.tui.canvas import CREASE, DIM, PAPER, Canvas
from keepfold.tui.messages import say


class Page:
    name = ""
    label = ""
    fkey = ""
    summary_key = ""

    def head(self, shell, now: float) -> tuple[str, str] | None:
        return self.label, say(self.summary_key)

    def hints(self, shell) -> list[tuple[str, str]]:
        return []

    def placeholder(self, shell) -> str:
        return say("input.placeholder")

    def tick(self, shell, now: float) -> None:
        return None

    def enter(self, shell, now: float) -> None:
        """The learner has just opened the page: start any read it needs (off the draw loop)."""

    def keys(self, shell, key: str, now: float) -> bool:
        return False

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        raise NotImplementedError


class Stub(Page):
    """A tab whose page a later task builds: it says so, and nothing else on it works yet."""

    def __init__(self, name: str, label: str, fkey: str, summary_key: str) -> None:
        self.name, self.label, self.fkey, self.summary_key = name, label, fkey, summary_key

    def placeholder(self, shell) -> str:
        return say("page.stub.placeholder")

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        canvas.put(grid.x, grid.top, say("page.coming"), fg=PAPER, bold=True)
        canvas.put(grid.x, grid.top + 1, say("page.coming.detail"), fg=DIM)
        canvas.put(grid.x, grid.top + 3, "\u2500" * min(grid.w, 40), fg=CREASE)
