from core.errors import DomainError
from core.jobs import enqueue
from domain import materials
from domain.contracts import CaseIn


def open_case(conn, body: CaseIn, actor):
    materials.face(conn, body.face_code)
    result = conn.execute(
        "INSERT INTO wipe_cases(case_ref,face_code,started_by) VALUES (%s,%s,%s) RETURNING *",
        (body.case_ref, body.face_code, actor),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO wipe_strips(case_id,strip_code,medium,passes) VALUES (%s,%s,%s,%s)",
            [(result["id"], row.strip_code, row.medium, row.passes) for row in body.strips],
        )
    return result


def submit(conn, row):
    if row["state"] not in {"collecting", "recheck"}:
        raise DomainError(409, "Only a collecting case, an exposure recheck or a held judge recheck can run blind scoring")
    job = enqueue(conn, "adjust_blind_wipe_marks", {"case_id": row["id"]})
    if row["excluded_judge"] is None:
        # Ordinary exposure recheck: clear the stale reason; judge holds keep their reason.
        conn.execute(
            "UPDATE wipe_cases SET state='queued',job_id=%s,hold_reason=NULL WHERE id=%s",
            (job["id"], row["id"]),
        )
    else:
        conn.execute(
            "UPDATE wipe_cases SET state='queued',job_id=%s WHERE id=%s", (job["id"], row["id"]),
        )
    return {"case_id": row["id"], "job_id": job["id"]}
