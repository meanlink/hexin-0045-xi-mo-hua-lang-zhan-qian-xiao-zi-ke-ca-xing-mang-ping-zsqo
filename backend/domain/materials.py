from core.errors import DomainError


def face(conn, code):
    row = conn.execute("SELECT * FROM gallery_faces WHERE code=%s", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Gallery label face not found")
    return row


def inventory(conn):
    return conn.execute(
        "SELECT f.*,c.id AS current_case,c.state AS review_state "
        "FROM gallery_faces f LEFT JOIN wipe_cases c ON c.face_code=f.code "
        "AND c.state IN ('collecting','queued','recheck','reusable','stocked') ORDER BY f.code",
    ).fetchall()


def history(conn, excluded_judge=None):
    if excluded_judge:
        return conn.execute(
            "SELECT reference,surface,medium,passes,judge,ordinal FROM wipe_calibration "
            "WHERE judge <> %s ORDER BY reference",
            (excluded_judge,),
        ).fetchall()
    return conn.execute(
        "SELECT reference,surface,medium,passes,judge,ordinal FROM wipe_calibration ORDER BY reference",
    ).fetchall()
