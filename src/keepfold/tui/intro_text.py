"""The words the intro shows, as one table of English source strings (ready for i18n).

The boot steps report short data keys (`not_set_up`, `vault_busy`...), never prose; this module
turns a step's label and detail into the short text of one boot-log row. A key that is not in
the table shows as itself with its underscores read as spaces, so a new step is never blank.
The wordmark, the mascot and the key names are not translated.
"""

TAGLINE = "your local second brain"
SMALL_NAME = "K E E P F O L D"  # when the terminal is too narrow for the big letters

LABELS = {
    "config": "config",
    "hub": "hub over ssh",
    "vault": "vault",
    "home": "pages",
    "index": "search index",
    "model": "meaning model",
    "brain": "brain",
}
ORDER = tuple(LABELS)  # the order the rows are shown in, whichever thread runs the step

LIVE = {"hub": "connecting"}  # the word before the live seconds while a step runs

DETAILS = {
    "config_unreadable": "config.yaml unreadable, defaults used",
    "hub_down": "the hub did not answer",
    "old_hub": "update keepfold on the hub",
    "not_joined": "this computer has not joined a hub",
    "not_set_up": "no vault yet, /setup",
    "vault_busy": "vault busy, retrying",
    "no_vault": "no vault",
    "not_downloaded": "not downloaded, words only",
    "ready": "ready",
    "running": "running",
    "off": "off",
    "current": "up to date",
    "needs_upgrade": "upgrade needed",
    "upgrading": "upgrading",
    "too_new": "made by a newer Keepfold",
    "unreadable": "unreadable",
}
PAGES = "{n:,} pages"  # the home step's detail is the page count
CONFIG_OK = "~/.keepfold/config.yaml \u00b7 {lang}"


def label(step: str) -> str:
    return LABELS.get(step, step.replace("_", " "))


def live(step: str, *, joined: bool) -> str:
    """The word shown before a running step's seconds ("" for most steps)."""
    return LIVE.get(step, "") if joined else ""


def detail(step: str, state: str, raw: str) -> str:
    """The row's detail text for a finished step; `raw` is what the step reported."""
    if state == "skipped":
        return DETAILS.get(raw, "") if raw else ""
    if state == "ok" and step == "home" and raw.isdigit():
        return PAGES.format(n=int(raw))
    if state == "ok" and step == "config" and raw:
        return CONFIG_OK.format(lang=raw)
    return DETAILS.get(raw, raw.replace("_", " "))
