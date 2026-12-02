from core.errors import DomainError
from domain import reviews
from domain.contracts import StockIn


def stock(conn, row, body: StockIn, actor):
    if row["state"] != "reusable" or row["started_by"] == actor:
        raise DomainError(409, "Only a reusable face with independent verification can enter a cabinet slot")
    conn.execute(
        "INSERT INTO cabinet_receipts(case_id,cabinet_slot,verifier,note) VALUES (%s,%s,%s,%s)",
        (row["id"], body.cabinet_slot, actor, body.note),
    )
    conn.execute("UPDATE wipe_cases SET state='stocked' WHERE id=%s", (row["id"],))
    return reviews.detail(conn, row["id"])


def issue(conn, row, display_ref, actor):
    if row["state"] != "stocked":
        if row["excluded_judge"] is not None:
            raise DomainError(409, "The face is held by a judge recheck; it can only be issued after a fresh pass")
        raise DomainError(409, "Issue only a verified, stocked sign face")
    conn.execute(
        "UPDATE cabinet_receipts SET display_ref=%s,issued_by=%s,issued_at=now() WHERE case_id=%s",
        (display_ref, actor, row["id"]),
    )
    conn.execute("UPDATE wipe_cases SET state='issued' WHERE id=%s", (row["id"],))
    return reviews.detail(conn, row["id"])


def shelves(conn):
    return conn.execute(
        "SELECT c.cabinet_slot,c.case_id,w.face_code,c.booked_at FROM cabinet_receipts c "
        "JOIN wipe_cases w ON w.id=c.case_id "
        "WHERE c.issued_at IS NULL AND c.released_at IS NULL ORDER BY c.cabinet_slot",
    ).fetchall()
