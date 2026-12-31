"""The Study page's review (no chat): GET /api/study/review lists the due cards (plain text:
study_review.queue); POST /api/study/review records one self-rated card as a `grade` event
through keepfold_grade's own code path (`_ambient_call`, as the 90-second check does), so the
levels fold treats it like any grade. The server stamps id, ts, day, source, predicted_p and
grader.client; the body names only the concept and the rating, and the question is the
concept's latest past ask, read here, never taken from the request.

GET /api/study/spotcheck offers the answers an AI app passed that the owner has not checked (a few
a day); POST /api/study/spotcheck `{"id", "right"}` is the owner's click on one, written as a
`spot_check` event through keepfold_log's own code path: Yes keeps the grade and makes it a checked
pass, No voids it and records the owner's wrong. The body names only the event and the click.

GET /api/study/unsure lists the concepts the student left unsure or skipped (planner.unsure, a fold
of the log, beside a plan's progress and never in it); POST /api/study/unsure `{"concept",
"reason"?, "action"?: "add"|"remove", "track"?}` is the owner's click on "Not sure / Skip for now",
Remove or Undo, written as an `unsure` event through keepfold_log's own code path; both answer
`{"items"}`.

POST /api/study/path starts a learning path: a `track` page written by keepfold_add's own code
path (`_ambient_call`), its `path` field set from the kind the learner picked.

POST /api/study/mock logs a timed section paper (quant, logical, verbal, coding) as an
assessment_result of kind `mock` through keepfold_log, the sections kept in the event.

GET /api/study/prep answers the morning prep prompt `{"text"}` (prep_prompt.build) for the Home
button to copy; nothing is written. POST /api/study/clip `{"url"}` saves one typed web address
as a page through `keepfold clip`'s own code (webclip.clip, so webfetch's rules apply); a page
that could not be saved is a ValueError with the clip report line."""

from __future__ import annotations

from datetime import UTC, date, datetime

from keepfold import learning_eval, levels, planner, study_review
from keepfold.app.routes._common import NotFound
from keepfold.app.routes.host import AppHost
from keepfold.catalog import Catalog, existing_id
from keepfold.events import EventLog
from keepfold.planner import unsure
from keepfold.render import plain
from keepfold.vault import Vault, VaultError


class StudyRoutes(AppHost):
    GET = {
        "/api/study/review": "study_review",
        "/api/study/spotcheck": "study_spotcheck",
        "/api/study/prep": "study_prep",
        "/api/study/unsure": "study_unsure",
    }
    POST = {
        "/api/study/review": "study_review_grade",
        "/api/study/spotcheck": "study_spotcheck_click",
        "/api/study/path": "study_path_new",
        "/api/study/mock": "study_mock",
        "/api/study/clip": "study_clip",
        "/api/study/unsure": "study_unsure_mark",
    }
    PATH_KINDS = ("placement", "coursework", "plan")
    TITLE_MAX = 120

    def study_prep(self) -> dict:
        from keepfold import prep_prompt

        return {"text": prep_prompt.build(self._vault(), datetime.now(UTC))}

    def _unsure_items(self, v) -> list[dict]:
        """The open list as plain text rows, newest first; a hidden concept never shows."""
        catalog = Catalog.load(v)
        hidden = planner.hidden(v, catalog)
        marks = unsure.open_marks(EventLog(v).iter_events(), levels.problem_concepts(v))
        return [
            {
                "concept": m.concept,
                "title": plain(catalog.entries[m.concept].title),
                "reason": m.reason,
                "track": m.track,
                "day": m.day,
            }
            for m in marks
            if m.concept in catalog.entries and m.concept not in hidden
        ]

    def study_unsure(self) -> dict:
        return {"items": self._unsure_items(self._vault())}

    def study_unsure_mark(self, body: dict) -> dict:
        """`{"concept": a concept id, "reason"?: unsure|skipped, "action"?: add|remove, "track"?}`;
        404 for a concept the app does not show; answers `{"items": the list now}`. The body names
        only these fields: the server stamps the event."""
        concept = body.get("concept")
        if not {"concept"} <= set(body) <= {"concept", "reason", "action", "track"}:
            raise ValueError('send {"concept": an id, "reason"?, "action"?: "add" or "remove"}')
        if not isinstance(concept, str):
            raise ValueError("concept must be a concept id.")
        v = self._vault()
        catalog = Catalog.load(v)
        if concept not in catalog.entries or concept in planner.hidden(v, catalog):
            raise NotFound
        payload = {k: body[k] for k in ("reason", "action", "track") if k in body}
        root = self.need_root()
        with self.reviewing:
            self._ambient_call(
                root,
                "keepfold_log",
                {"kind": "unsure", "payload": {"concept": concept, **payload}},
                "Unsure list in the Keepfold app",
            )
            items = self._unsure_items(v)
        return {"items": items}

    def study_clip(self, body: dict) -> dict:
        from keepfold import webclip
        from keepfold.app.routes._common import URL_ONLY

        url = body.get("url")
        if set(body) != {"url"} or not isinstance(url, str) or not URL_ONLY.fullmatch(url.strip()):
            raise ValueError('send {"url": one http or https address}')
        r = webclip.clip(self._vault(), [url.strip()])
        said = webclip.report_line(r)
        if not (r["imported"] or r.get("updated") or r["duplicate"]):
            raise ValueError(said)
        return {"said": said}

    def study_review(self) -> dict:
        return study_review.queue(self._vault(), datetime.now(UTC))

    def _spot_offer(self, v) -> list[dict]:
        """The cards offered now: learning_eval.spot_cards over the log, never a hidden concept."""
        from keepfold.catalog import Catalog

        catalog = Catalog.load(v)
        events = list(EventLog(v).iter_events())
        return learning_eval.spot_cards(events, self._today(), planner.hidden(v, catalog))

    def study_spotcheck(self) -> dict:
        """`{"cards": [{id, concept, title, question, answer, key}]}`, plain text."""
        from keepfold.catalog import Catalog
        from keepfold.render import plain

        v = self._vault()
        entries = Catalog.load(v).entries
        return {
            "cards": [
                {
                    "id": r["event_id"],
                    "concept": r["concept"],
                    "title": plain(entries[r["concept"]].title) if r["concept"] in entries else "",
                    "question": plain(r["question"], study_review.QUESTION_MAX),
                    "answer": plain(r["answer"], study_review.ANSWER_MAX),
                    "key": plain(r["key"], study_review.ANSWER_MAX),
                }
                for r in self._spot_offer(v)
            ]
        }

    def study_spotcheck_click(self, body: dict) -> dict:
        """`{"id": a card's id, "right": true|false}`; 404 for an event the app does not offer now.
        Yes keeps the model's verdict (a checked pass); No records the owner's verdict, wrong.
        Answers `{"recorded": true, "left": cards still offered}`."""
        cid, right = body.get("id"), body.get("right")
        if set(body) != {"id", "right"} or not isinstance(cid, str) or type(right) is not bool:
            raise ValueError('send {"id": a card id, "right": true or false}')
        root = self.need_root()
        with self.reviewing:  # one click at a time; the offer is checked inside it
            v = self._vault()
            if cid not in {r["event_id"] for r in self._spot_offer(v)}:
                raise NotFound
            payload = {"event_id": cid, "verdict": "correct" if right else "wrong"}
            self._ambient_call(
                root,
                "keepfold_log",
                {"kind": "spot_check", "payload": payload},
                "Answer checked in the Keepfold app",
            )
            left = len(self._spot_offer(v))
        return {"recorded": True, "left": left}

    def study_review_grade(self, body: dict) -> dict:
        """`{"id": concept, "rating": 1..4}` (Again, Hard, Good, Easy); 404 for a concept the
        review would not offer now (unknown, private, not due, never asked); answers
        `{"recorded": true, "due": cards still due}`."""
        cid, rating = body.get("id"), body.get("rating")
        if set(body) != {"id", "rating"} or not isinstance(cid, str):
            raise ValueError('send {"id": a concept id, "rating": 1 to 4}')
        if type(rating) is not int or rating not in study_review.RATINGS:  # not True, not 2.0
            raise ValueError("rating must be 1 (Again), 2 (Hard), 3 (Good) or 4 (Easy).")
        root = self.need_root()
        with self.reviewing:  # one click at a time; the offer is checked inside it
            v = self._vault()
            kwargs = study_review.grade_kwargs(v, cid, rating, datetime.now(UTC))
            if kwargs is None:
                raise NotFound
            self._ambient_call(root, "keepfold_grade", kwargs, "Review in the Keepfold app")
            due = study_review.queue(v, datetime.now(UTC))["due"]
        return {"recorded": True, "due": due}

    def study_path_new(self, body: dict) -> dict:
        """`{"title", "kind": placement|coursework|plan, "deadline"?: "YYYY-MM-DD"}`; answers
        `{"id": the track's id, "path": the path's key}`. The server sets path and status; the
        body reaches the tool only through these checked fields."""
        if not {"title", "kind"} <= set(body) <= {"title", "kind", "deadline"}:
            raise ValueError('send {"title": a name, "kind": placement, coursework or plan}')
        title, kind = self._path_title(body["title"]), body["kind"]
        if kind not in self.PATH_KINDS:
            raise ValueError("kind must be placement, coursework or plan.")
        root = self.need_root()
        paths = {str(n.fields.get("path")) for n in Vault(root).iter_notes("track")}
        key = existing_id(title, paths.__contains__) if kind == "plan" else kind
        if kind == "plan" and key in self.PATH_KINDS:
            key += "-plan"  # a plan named "Placement" stays a plan, not the placement path
        fields = {"path": key, "status": "active"}
        if "deadline" in body:
            fields["deadline"] = self._goal_day(body["deadline"])
        if not fields["path"]:
            del fields["path"]  # a title with no letter or digit: a path of its own id
        with self.reviewing:
            out = self._ambient_call(
                root,
                "keepfold_add",
                {"kind": "track", "title": title, "fields": fields},
                "Learning path started in the Keepfold app",
            )
        return {"id": out["id"], "path": fields.get("path") or out["id"]}

    def _path_title(self, title: object) -> str:
        """The name, stripped: one line of 1 to TITLE_MAX characters."""
        if not isinstance(title, str) or not (title := title.strip()):
            raise ValueError("Give the path a name.")
        if len(title) > self.TITLE_MAX or "\n" in title or "\r" in title:
            raise ValueError(f"The name is one line of up to {self.TITLE_MAX} characters.")
        return title

    @staticmethod
    def _goal_day(value: object) -> str:
        """`value` if it is a real day written YYYY-MM-DD."""
        try:
            if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
        raise ValueError("The goal date must be a real day, as YYYY-MM-DD.")

    def study_mock(self, body: dict) -> dict:
        """`{"sections": {quant|logical|verbal|coding: {correct, total, seconds}}}`: a timed
        paper's result, logged as an assessment of kind `mock` by keepfold_log's own code path
        (outcome taken, `score` the marks as `correct/total`, the per-section rows kept in the
        event for the trend). The server names the page and sets the date; answers `{"id"}`."""
        if set(body) != {"sections"}:
            raise ValueError('send {"sections": {"quant": {"correct", "total", "seconds"}}}')
        try:  # the boundary check speaks VaultError; the route answers ValueError
            sections = planner.check_sections(body["sections"])
        except VaultError as e:
            raise ValueError(str(e)) from None
        if sections is None:
            raise ValueError("sections must be an object with at least one section.")
        root = self.need_root()
        with self.reviewing:
            aid = f"mock-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')[:-3]}"
            payload = {
                "assessment": aid,
                "assessment_kind": "mock",
                "outcome": "taken",
                "score": planner.sections_score(sections),
                "date": self._today(),
                "sections": sections,
            }
            self._ambient_call(
                root,
                "keepfold_log",
                {"kind": "assessment_result", "payload": payload},
                "Timed paper logged in the Keepfold app",
            )
        return {"id": aid}
