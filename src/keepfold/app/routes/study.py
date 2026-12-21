"""The Study page's review (no chat): GET /api/study/review lists the due cards (plain text:
study_review.queue); POST /api/study/review records one self-rated card as a `grade` event
through keepfold_grade's own code path (`_ambient_call`, as the 90-second check does), so the
levels fold treats it like any grade. The server stamps id, ts, day, source, predicted_p and
grader.client; the body names only the concept and the rating, and the question is the
concept's latest past ask, read here, never taken from the request."""

from __future__ import annotations

from datetime import UTC, datetime

from keepfold import study_review
from keepfold.app.routes._common import NotFound


class StudyRoutes:
    GET = {"/api/study/review": "study_review"}
    POST = {"/api/study/review": "study_review_grade"}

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
