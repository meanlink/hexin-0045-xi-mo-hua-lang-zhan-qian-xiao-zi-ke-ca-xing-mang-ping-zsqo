from collections import Counter

from core.errors import DomainError
from domain.contracts import MarkIn


def record(conn, row, strip, body: MarkIn):
    if row["state"] not in {"collecting", "recheck"}:
        raise DomainError(409, "Blind mark collection is closed")
    if row["excluded_judge"] is not None:
        raise DomainError(409, "The case is held by a judge recheck; blind marks are frozen")
    exists = conn.execute(
        "SELECT 1 FROM wipe_strips WHERE case_id=%s AND strip_code=%s", (row["id"], strip),
    ).fetchone()
    if exists is None:
        raise DomainError(404, "Blind wipe strip not found")
    return conn.execute(
        "INSERT INTO blind_marks(case_id,strip_code,judge,ordinal) VALUES (%s,%s,%s,%s) RETURNING *",
        (row["id"], strip, body.judge, body.ordinal),
    ).fetchone()


def coverage(strips, marks, judges):
    by_judge = Counter(row["judge"] for row in marks)
    by_strip = Counter(row["strip_code"] for row in marks)
    counts = {judge: by_judge[judge] for judge in judges}
    if any(by_strip[strip["strip_code"]] < 2 for strip in strips):
        return counts, "each_strip_needs_two_independent_marks"
    if min(counts.values()) == 0 or max(counts.values()) - min(counts.values()) > 1:
        return counts, "panel_assignments_unbalanced"
    return counts, None


def remaining_panel(judges, excluded_judge):
    return [judge for judge in judges if judge != excluded_judge]
