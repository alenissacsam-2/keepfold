"""The interface language: `GET /api/app/language` says what is shown, what the
OS would pick and what can be chosen; `POST` stores the choice as `app.language` (or clears it)
through `desktop._merge_app`, then relabels the tray when the desktop shell can."""

from __future__ import annotations

import contextlib

from keepfold.app.routes.host import AppHost


class LangRoutes(AppHost):
    GET = {"/api/app/language": "language_get", "/api/appearance": "appearance"}
    POST = {"/api/app/language": "language_set"}

    def appearance(self) -> dict:
        """The Appearance and sound page has no answer of its own: Language and the capture key
        each read theirs. This only lets the page load like every other section."""
        return {}

    def language_get(self) -> dict:
        from keepfold import i18n
        from keepfold.app import desktop

        shown = i18n.languages()
        chosen = desktop._app_cfg().get("language")
        return {
            "language": i18n.current(),
            "chosen": isinstance(chosen, str) and chosen in {m["code"] for m in shown},
            "detected": i18n.detect(),
            "languages": [
                {k: m.get(k) for k in ("code", "name", "english", "status")} for m in shown
            ],
        }

    def language_set(self, body: dict) -> dict:
        """`{"language": code}` picks a language; `{"language": null}` goes back to the OS's."""
        from keepfold import i18n
        from keepfold.app import desktop

        if set(body) != {"language"}:
            raise ValueError('send {"language": a language code, or null}')
        code = body["language"]
        if code is None:
            desktop._merge_app(lambda a: {k: v for k, v in a.items() if k != "language"})
        elif isinstance(code, str) and code in {m["code"] for m in i18n.languages()}:
            desktop._merge_app(lambda a: {**a, "language": code})
        else:
            raise ValueError("that language is not available")
        refresh = getattr(self.desktop, "refresh_tray", None)  # the tray's labels
        if callable(refresh):
            # a tray hiccup must not fail a saved choice
            with contextlib.suppress(Exception):
                refresh()
        return self.language_get()
