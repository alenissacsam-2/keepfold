"""The Study page's review (no chat): GET /api/study/review lists the due cards (plain text:
study_review.queue); POST /api/study/review records one self-rated card as a `grade` event
through keepfold_grade's own code path (`_ambient_call`, as the 90-second check does), so the
levels fold treats it like any grade. The server stamps id, ts, day, source, predicted_p and
grader.client; the body names only the concept and the rating, and the question is the
concept's latest past ask, read here, never taken from the request.

POST /api/study/path starts a learning path: a `track` page written by keepfold_add's own code
path (`_ambient_call`), its `path` field set from the kind the learner picked.

POST /api/study/mock logs a timed section paper (quant, logical, verbal, coding) as an
assessment_result of kind `mock` through keepfold_log, the sections kept in the event."""

from __future__ import annotations

from datetime import UTC, date, datetime

from keepfold import planner, study_review
from keepfold.app.routes._common import NotFound
from keepfold.catalog import page_slug
from keepfold.vault import VaultError


class StudyRoutes:
    GET = {"/api/study/review": "study_review"}
    POST = {
        "/api/study/review": "study_review_grade",
        "/api/study/path": "study_path_new",
        "/api/study/mock": "study_mock",
    }
    PATH_KINDS = ("placement", "coursework", "plan")
    TITLE_MAX = 120

    def study_review(self) -> dict:
        return study_review.queue(self._vault(), datetime.now(UTC))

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
            asked = study_review.asks(v)
            if cid not in study_review.due_ids(v, datetime.now(UTC), asked):
                raise NotFound
            verdict, confidence, said = study_review.RATINGS[rating]
            kwargs = {
                "concept": cid,
                "question": str(asked[cid]["question"]),
                "item_type": str(asked[cid].get("item_type") or "recall"),
                "learner_answer": said,
                "verdict": verdict,
                **({"confidence": confidence} if confidence else {}),
            }
            self._ambient_call(root, "keepfold_grade", kwargs, "Review in the Keepfold app")
            due = len(study_review.due_ids(v, datetime.now(UTC), asked))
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
        key = page_slug(title) if kind == "plan" else kind
        if kind == "plan" and key in self.PATH_KINDS:
            key += "-plan"  # a plan named "Placement" stays a plan, not the placement path
        fields = {"path": key, "status": "active"}
        if "deadline" in body:
            fields["deadline"] = self._goal_day(body["deadline"])
        if not fields["path"]:
            del fields["path"]  # a title with no letter or digit: a path of its own id
        root = self.need_root()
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
        try:
            sections = planner.check_sections(body["sections"])
        except (
            VaultError
        ) as e:  # the boundary check speaks VaultError; the route answers ValueError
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
