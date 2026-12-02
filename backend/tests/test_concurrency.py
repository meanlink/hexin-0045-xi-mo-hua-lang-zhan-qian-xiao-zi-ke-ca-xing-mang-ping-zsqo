import pytest

from core.db import transaction
from core.errors import DomainError
from domain import cabinet, rechecks, reviews
from tests.conftest import _RecheckIn, make_stocked_case

STRIPS = ["S-1", "S-2", "S-3"]
EXCLUDED = "J-SLOW"


def _high_marks():
    return {s: [("J-CENTER", 4), ("J-RICH", 4), ("J-SLOW", 3)] for s in STRIPS}


def test_registration_lock_blocks_concurrent_issue_first_commit_wins(fresh_db):
    # Registration and issue target the same stocked face. Row locks (FOR UPDATE)
    # serialise the two writes; the transaction that commits first settles the face.
    # Here registration commits first, so the subsequent issue must be refused with 409.
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-RACE", "FACE-LAM-07", "CAB-RACE", _high_marks())

    # Registration locks the stocked rows (FOR UPDATE OF w) inside its transaction and
    # commits the hold before the issue gets a chance to book the face.
    with transaction() as conn:
        rechecks.register(conn, _RecheckIn(EXCLUDED, "scale reversed"), 1)

    # A competing issue now observes the queued/held state and is rejected.
    with pytest.raises(DomainError) as exc:
        with transaction() as conn:
            cabinet.issue(conn, reviews.case(conn, case_id, lock=True), "SHOW-RACE-01", 2)
    assert exc.value.status == 409
    assert "judge recheck" in exc.value.detail.lower()

    with transaction() as conn:
        case = reviews.case(conn, case_id)
        assert case["state"] == "queued"            # registration committed first
        assert case["excluded_judge"] == EXCLUDED
        receipt = conn.execute(
            "SELECT * FROM cabinet_receipts WHERE case_id=%s", (case_id,)
        ).fetchone()
        assert receipt["issued_at"] is None         # never issued
        assert receipt["released_at"] is None       # still held in its slot pending verdict


def test_issue_first_then_registration_skips_the_issued_face(fresh_db):
    # Reverse ordering: the issue commits before registration, so registration finds
    # nothing stocked to hold and the issued face keeps its original verdict.
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-RACE2", "FACE-LAM-07", "CAB-RACE2", _high_marks())

    with transaction() as conn:
        cabinet.issue(conn, reviews.case(conn, case_id, lock=True), "SHOW-RACE-02", 2)

    with transaction() as conn:
        outcome = rechecks.register(conn, _RecheckIn(EXCLUDED, "scale reversed"), 1)
    assert outcome["held_case_ids"] == []
    with transaction() as conn:
        assert reviews.case(conn, case_id)["state"] == "issued"
