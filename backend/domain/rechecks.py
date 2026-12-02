from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from core.errors import DomainError
from core.jobs import enqueue

VACATE_COVERAGE = "panel_coverage_failed_after_judge_excluded"
VACATE_THRESHOLD = "neutral_probability_below_threshold"


def judge(conn, code):
    row = conn.execute("SELECT * FROM scoring_panels WHERE code=%s", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Scoring panel member not found")
    return row


def register(conn, body, actor):
    judge(conn, body.judge)
    try:
        recheck = conn.execute(
            "INSERT INTO judge_rechecks(judge,requested_by,note) VALUES (%s,%s,%s) RETURNING *",
            (body.judge, actor, body.note),
        ).fetchone()
    except UniqueViolation as exc:
        # Unique index one_open_recheck_per_judge serialises overlapping registrations.
        raise DomainError(409, "An open recheck already exists for this panel member") from exc

    # LOCK the stocked cases this judge marked. Rows locked here cannot be issued by a
    # concurrent transaction; whichever transaction commits first settles the conflict.
    held = conn.execute(
        "SELECT w.* FROM wipe_cases w WHERE w.state='stocked' AND EXISTS ("
        "SELECT 1 FROM blind_marks m WHERE m.case_id=w.id AND m.judge=%s) "
        "ORDER BY w.id FOR UPDATE OF w",
        (body.judge,),
    ).fetchall()

    held_ids = []
    for row in held:
        receipt = conn.execute(
            "SELECT cabinet_slot FROM cabinet_receipts WHERE case_id=%s", (row["id"],),
        ).fetchone()
        conn.execute(
            "INSERT INTO judge_recheck_holds(recheck_id,case_id,cabinet_slot,hold_reason) "
            "VALUES (%s,%s,%s,%s)",
            (recheck["id"], row["id"], receipt["cabinet_slot"], "judge_recheck_pending"),
        )
        conn.execute(
            "UPDATE wipe_cases SET state='queued',hold_reason='judge_recheck_pending',"
            "excluded_judge=%s,model_digest=NULL WHERE id=%s",
            (body.judge, row["id"]),
        )
        job = enqueue(conn, "adjust_blind_wipe_marks", {"case_id": row["id"]})
        conn.execute("UPDATE wipe_cases SET job_id=%s WHERE id=%s", (job["id"], row["id"]))
        held_ids.append(row["id"])

    if not held_ids:
        conn.execute(
            "UPDATE judge_rechecks SET status='completed',closed_at=now() WHERE id=%s", (recheck["id"],),
        )
        recheck = conn.execute("SELECT * FROM judge_rechecks WHERE id=%s", (recheck["id"],)).fetchone()
    return {
        "recheck_id": recheck["id"],
        "judge": body.judge,
        "status": recheck["status"],
        "held_case_ids": held_ids,
        "held_count": len(held_ids),
    }


def active_hold_row(conn, case_id):
    return conn.execute(
        "SELECT * FROM judge_recheck_holds WHERE case_id=%s "
        "AND outcome IN ('held','fit_failed') ORDER BY id DESC LIMIT 1 FOR UPDATE",
        (case_id,),
    ).fetchone()


def retain(conn, case_id, hold, evidence):
    # Re-passed: keep the original cabinet slot, the face stays in stock.
    conn.execute(
        "UPDATE judge_recheck_holds SET outcome='retained',evidence=%s,decided_at=now() WHERE id=%s",
        (Jsonb(evidence), hold["id"]),
    )
    conn.execute(
        "UPDATE wipe_cases SET state='stocked',hold_reason=NULL WHERE id=%s", (case_id,),
    )
    maybe_close(conn, hold["recheck_id"])


def vacate(conn, case_id, hold, reason, evidence):
    # Missing coverage or below threshold: release the slot and make it reusable.
    conn.execute(
        "UPDATE cabinet_receipts SET released_at=now(),release_reason=%s WHERE case_id=%s AND released_at IS NULL",
        (reason, case_id),
    )
    conn.execute(
        "UPDATE judge_recheck_holds SET outcome='vacated',hold_reason=%s,evidence=%s,decided_at=now() WHERE id=%s",
        (reason, Jsonb(evidence), hold["id"]),
    )
    conn.execute(
        "UPDATE wipe_cases SET state='rejected',hold_reason=%s WHERE id=%s", (reason, case_id),
    )
    maybe_close(conn, hold["recheck_id"])


def mark_fit_failed(conn, case_id, hold, reason, evidence):
    # The slot stays locked; the operator may retry scoring after the fit is fixed.
    conn.execute(
        "UPDATE judge_recheck_holds SET outcome='fit_failed',hold_reason=%s,evidence=%s,decided_at=now() WHERE id=%s",
        (reason, Jsonb(evidence), hold["id"]),
    )
    conn.execute(
        "UPDATE wipe_cases SET state='recheck',hold_reason=%s WHERE id=%s", (reason, case_id),
    )


def maybe_close(conn, recheck_id):
    pending = conn.execute(
        "SELECT 1 FROM judge_recheck_holds WHERE recheck_id=%s AND outcome IN ('held','fit_failed') LIMIT 1",
        (recheck_id,),
    ).fetchone()
    if pending is None:
        conn.execute(
            "UPDATE judge_rechecks SET status='completed',closed_at=now() "
            "WHERE id=%s AND status='open'",
            (recheck_id,),
        )


def recheck_detail(conn, recheck_id):
    row = conn.execute("SELECT * FROM judge_rechecks WHERE id=%s", (recheck_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Judge recheck not found")
    row["holds"] = conn.execute(
        "SELECT h.id,h.case_id,w.face_code,h.cabinet_slot,h.outcome,h.hold_reason,h.evidence,"
        "h.created_at,h.decided_at FROM judge_recheck_holds h "
        "JOIN wipe_cases w ON w.id=h.case_id WHERE h.recheck_id=%s ORDER BY h.id",
        (recheck_id,),
    ).fetchall()
    return row


def case_basis(conn, case_id):
    # The return record basis: original verdict still readable, plus every hold decision.
    receipt = conn.execute("SELECT * FROM cabinet_receipts WHERE case_id=%s", (case_id,)).fetchone()
    holds = conn.execute(
        "SELECT h.id,h.recheck_id,r.judge AS excluded_judge,h.cabinet_slot,h.outcome,h.hold_reason,"
        "h.evidence,h.created_at,h.decided_at FROM judge_recheck_holds h "
        "JOIN judge_rechecks r ON r.id=h.recheck_id WHERE h.case_id=%s ORDER BY h.id",
        (case_id,),
    ).fetchall()
    return {"case_id": case_id, "cabinet_receipt": receipt, "recheck_holds": holds}
