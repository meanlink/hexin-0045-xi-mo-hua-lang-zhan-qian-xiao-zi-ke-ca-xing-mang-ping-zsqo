import pytest

from core.errors import DomainError
from core.db import transaction
from domain import cabinet, intake, marks, rechecks, reviews
from tests.conftest import _MarkIn, _RecheckIn, make_stocked_case

STRIPS = ["S-1", "S-2", "S-3"]
EXCLUDED = "J-SLOW"
ADMIN, OPERATOR = 1, 2


def _balanced_marks(triples):
    """triples: per-strip (center, rich, slow) ordinals; every judge marks every strip."""
    return {
        strip: [("J-CENTER", t[0]), ("J-RICH", t[1]), ("J-SLOW", t[2])]
        for strip, t in zip(STRIPS, triples)
    }


def _run_pending_jobs():
    """Drain every queued scoring job the way the queue worker would."""
    from domain.tasks import run
    with transaction() as conn:
        jobs = conn.execute(
            "SELECT id, kind, payload FROM jobs WHERE status='queued' ORDER BY id"
        ).fetchall()
    for job in jobs:
        with transaction() as conn:
            conn.execute("UPDATE jobs SET status='succeeded' WHERE id=%s", (job["id"],))
            run(conn, job["kind"], job["payload"])


# ------------------------------------------------------------- retained: stays in slot

def test_recheck_passes_face_keeps_original_slot(fresh_db):
    # Full-panel high marks; excluding J-SLOW leaves (4,4) on every strip -> still passes.
    data = _balanced_marks([(4, 4, 3), (4, 4, 3), (4, 4, 3)])
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-RETAIN", "FACE-LAM-07", "CAB-KEEP", data)

    with transaction() as conn:
        outcome = rechecks.register(conn, _RecheckIn(EXCLUDED, "scale possibly reversed"), ADMIN)
    assert outcome["held_case_ids"] == [case_id]
    assert outcome["held_count"] == 1

    _run_pending_jobs()

    with transaction() as conn:
        case = reviews.case(conn, case_id)
        assert case["state"] == "stocked"            # back in stock, slot reusable
        assert case["excluded_judge"] == EXCLUDED
        receipt = conn.execute(
            "SELECT * FROM cabinet_receipts WHERE case_id=%s", (case_id,)
        ).fetchone()
        assert receipt["cabinet_slot"] == "CAB-KEEP"  # original slot kept
        assert receipt["released_at"] is None         # not vacated
        hold = reviews.active_hold(conn, case_id)
        assert hold is None                            # live hold resolved
        basis = rechecks.case_basis(conn, case_id)
        assert basis["recheck_holds"][0]["outcome"] == "retained"
        assert basis["recheck_holds"][0]["evidence"]["strip_probabilities"]
        # Once every held face is decided, the recheck closes itself.
        record = rechecks.recheck_detail(conn, outcome["recheck_id"])
        assert record["status"] == "completed"
        assert record["closed_at"] is not None
        # Slot still appears in the cabinet.
        slots = [row["cabinet_slot"] for row in cabinet.shelves(conn)]
        assert "CAB-KEEP" in slots


# ------------------------------------------------------------- vacated: missing coverage

def test_recheck_vacates_when_exclusion_leaves_too_few_marks(fresh_db):
    # Full-panel coverage passes: S-1 has two marks (CENTER + SLOW), S-2/S-3 have all
    # three judges. Excluding J-SLOW leaves S-1 with a single judge -> coverage fails.
    data = {
        "S-1": [("J-CENTER", 4), ("J-SLOW", 3)],
        "S-2": [("J-CENTER", 4), ("J-RICH", 4), ("J-SLOW", 3)],
        "S-3": [("J-CENTER", 4), ("J-RICH", 4), ("J-SLOW", 3)],
    }
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-COVERAGE", "FACE-LAM-07", "CAB-COV", data)

    with transaction() as conn:
        rechecks.register(conn, _RecheckIn(EXCLUDED, "scale possibly reversed"), ADMIN)
    _run_pending_jobs()

    with transaction() as conn:
        case = reviews.case(conn, case_id)
        assert case["state"] == "rejected"
        receipt = conn.execute(
            "SELECT * FROM cabinet_receipts WHERE case_id=%s", (case_id,)
        ).fetchone()
        assert receipt["released_at"] is not None
        assert receipt["release_reason"] == rechecks.VACATE_COVERAGE
        hold = rechecks.case_basis(conn, case_id)["recheck_holds"][0]
        assert hold["outcome"] == "vacated"
        assert hold["hold_reason"] == rechecks.VACATE_COVERAGE
        # Freed slot disappears from the cabinet and can be reused.
        slots = [row["cabinet_slot"] for row in cabinet.shelves(conn)]
        assert "CAB-COV" not in slots


# ------------------------------------------------------------- vacated: below threshold

def test_recheck_vacates_when_reprobability_below_threshold(fresh_db):
    # Matte face, all three judges per strip. The full-panel verdict passes (0.702),
    # but excluding strict J-RICH drops the remaining two-judge probability to 0.526.
    data = _balanced_marks([(4, 4, 2), (4, 4, 2), (4, 4, 2)])
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-THRESH", "FACE-MAT-06", "CAB-LOW", data)
        original = conn.execute(
            "SELECT strip_code,neutral_probability FROM wipe_estimates WHERE case_id=%s ORDER BY strip_code",
            (case_id,),
        ).fetchall()
        assert all(row["neutral_probability"] >= 0.65 for row in original)

    with transaction() as conn:
        rechecks.register(conn, _RecheckIn("J-RICH", "strict scale reversed"), ADMIN)
    _run_pending_jobs()

    with transaction() as conn:
        case = reviews.case(conn, case_id)
        assert case["state"] == "rejected"
        assert case["model_digest"]          # the refit succeeded even though the verdict failed
        receipt = conn.execute(
            "SELECT * FROM cabinet_receipts WHERE case_id=%s", (case_id,)
        ).fetchone()
        assert receipt["release_reason"] == rechecks.VACATE_THRESHOLD
        new_estimates = conn.execute(
            "SELECT neutral_probability FROM wipe_estimates WHERE case_id=%s", (case_id,)
        ).fetchall()
        assert all(row["neutral_probability"] < 0.65 for row in new_estimates)
        hold = rechecks.case_basis(conn, case_id)["recheck_holds"][0]
        assert hold["outcome"] == "vacated"
        assert hold["evidence"]["threshold"] == 0.65


# ------------------------------------------------------------- other faces keep issuing

def test_unaffected_face_still_issues_while_another_is_held(fresh_db):
    held_data = _balanced_marks([(4, 4, 3)] * 3)
    free_data = _balanced_marks([(4, 4, 4)] * 3)
    with transaction() as conn:
        held_id = make_stocked_case(conn, "GALLERY-HELD", "FACE-LAM-07", "CAB-H", held_data)
        # A different face the suspect never marks.
        free_id = make_stocked_case(conn, "GALLERY-FREE", "FACE-COAT-04", "CAB-F", free_data)
        # Remove every J-SLOW mark from the free case so registration does not touch it.
        conn.execute("DELETE FROM blind_marks WHERE case_id=%s AND judge=%s", (free_id, EXCLUDED))

    with transaction() as conn:
        result = rechecks.register(conn, _RecheckIn(EXCLUDED, "scale reversed"), ADMIN)
    assert result["held_case_ids"] == [held_id]

    # The free face issues normally.
    with transaction() as conn:
        detail = cabinet.issue(conn, reviews.case(conn, free_id, lock=True), "SHOW-WEST-03", OPERATOR)
        assert detail["state"] == "issued"

    # The held face cannot be issued while queued for re-judgement.
    with transaction() as conn:
        with pytest.raises(DomainError) as exc:
            cabinet.issue(conn, reviews.case(conn, held_id, lock=True), "SHOW-EAST-01", OPERATOR)
        assert exc.value.status == 409


# ------------------------------------------------------------- already-issued is untouched

def test_registration_skips_already_issued_face_but_keeps_original_verdict(fresh_db):
    data = _balanced_marks([(4, 4, 3)] * 3)
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-ISSUED", "FACE-LAM-07", "CAB-I", data)
        before = reviews.detail(conn, case_id)
        old_prob = {row["strip_code"]: row["neutral_probability"] for row in before["strips"]}
        cabinet.issue(conn, reviews.case(conn, case_id, lock=True), "SHOW-OLD-09", OPERATOR)

    with transaction() as conn:
        result = rechecks.register(conn, _RecheckIn(EXCLUDED, "scale reversed"), ADMIN)
    assert result["held_case_ids"] == []
    assert result["status"] == "completed"

    with transaction() as conn:
        case = reviews.case(conn, case_id)
        assert case["state"] == "issued"
        # Original verdict remains queryable.
        after = reviews.detail(conn, case_id)
        new_prob = {row["strip_code"]: row["neutral_probability"] for row in after["strips"]}
        assert new_prob == old_prob
        assert after["cabinet"]["display_ref"] == "SHOW-OLD-09"
        assert rechecks.case_basis(conn, case_id)["recheck_holds"] == []


# ------------------------------------------------------------- duplicate registration blocked

def test_second_open_registration_for_same_judge_is_rejected(fresh_db):
    data = _balanced_marks([(4, 4, 3)] * 3)
    with transaction() as conn:
        make_stocked_case(conn, "GALLERY-DUP", "FACE-LAM-07", "CAB-D", data)
    with transaction() as conn:
        rechecks.register(conn, _RecheckIn(EXCLUDED, "first"), ADMIN)
    with transaction() as conn:
        with pytest.raises(DomainError) as exc:
            rechecks.register(conn, _RecheckIn(EXCLUDED, "second"), ADMIN)
        assert exc.value.status == 409


# ------------------------------------------------------------- fit failure is retryable, slot locked

def test_fit_failure_keeps_slot_locked_and_retry_then_passes(fresh_db, monkeypatch):
    data = _balanced_marks([(4, 4, 3)] * 3)
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-RETRY", "FACE-LAM-07", "CAB-R", data)
    with transaction() as conn:
        rechecks.register(conn, _RecheckIn(EXCLUDED, "scale reversed"), ADMIN)

    # Force the ordinal fit to fail once.
    import domain.ordinal as ordinal
    real_learn = ordinal.learn
    def boom(rows, reviewers):
        raise ValueError("ordered_likelihood_fit_did_not_converge")
    monkeypatch.setattr(ordinal, "learn", boom)
    _run_pending_jobs()

    with transaction() as conn:
        case = reviews.case(conn, case_id)
        assert case["state"] == "recheck"
        assert case["hold_reason"] == "ordered_likelihood_fit_did_not_converge"
        hold = reviews.active_hold(conn, case_id)
        assert hold["outcome"] == "fit_failed"
        # While a fit_failed hold is pending, the recheck itself stays open.
        open_record = conn.execute(
            "SELECT status FROM judge_rechecks WHERE id=%s", (hold["recheck_id"],)
        ).fetchone()
        assert open_record["status"] == "open"
        receipt = conn.execute(
            "SELECT * FROM cabinet_receipts WHERE case_id=%s", (case_id,)
        ).fetchone()
        assert receipt["released_at"] is None          # slot still locked/held
        # Issuing while the fit failed is refused.
        with pytest.raises(DomainError):
            cabinet.issue(conn, reviews.case(conn, case_id, lock=True), "SHOW-X", OPERATOR)

    # Retry after the model recovers.
    monkeypatch.setattr(ordinal, "learn", real_learn)
    with transaction() as conn:
        intake.submit(conn, reviews.case(conn, case_id, lock=True))
    _run_pending_jobs()

    with transaction() as conn:
        case = reviews.case(conn, case_id)
        assert case["state"] == "stocked"
        assert reviews.active_hold(conn, case_id) is None
        assert rechecks.case_basis(conn, case_id)["recheck_holds"][-1]["outcome"] == "retained"
        closed = rechecks.recheck_detail(conn, hold["recheck_id"])
        assert closed["status"] == "completed"


# ------------------------------------------------------------- frozen marks while held

def test_blind_marks_are_frozen_while_held(fresh_db):
    data = _balanced_marks([(4, 4, 3)] * 3)
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-FROZEN", "FACE-LAM-07", "CAB-Z", data)
    with transaction() as conn:
        rechecks.register(conn, _RecheckIn(EXCLUDED, "scale reversed"), ADMIN)
    with transaction() as conn:
        with pytest.raises(DomainError) as exc:
            marks.record(conn, reviews.case(conn, case_id, lock=True), "S-1",
                         _MarkIn("J-CENTER", 2))
        assert exc.value.status == 409


# ------------------------------------------------------------- calibration exclusion

def test_calibration_history_excludes_suspect_rows(fresh_db):
    with transaction() as conn:
        full = __import__("domain.materials", fromlist=["x"]).history(conn)
        reduced = __import__("domain.materials", fromlist=["x"]).history(conn, EXCLUDED)
    assert len(full) == 216
    assert len(reduced) == 144
    assert all(row["judge"] != EXCLUDED for row in reduced)
