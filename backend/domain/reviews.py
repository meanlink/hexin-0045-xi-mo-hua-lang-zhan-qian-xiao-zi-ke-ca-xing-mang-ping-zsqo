from core.errors import DomainError


def case(conn, item, *, lock=False):
    query = "SELECT * FROM wipe_cases WHERE id=%s"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (item,)).fetchone()
    if row is None:
        raise DomainError(404, "Wipe return review not found")
    return row


def detail(conn, item):
    row = case(conn, item)
    row["strips"] = conn.execute(
        "SELECT s.strip_code,s.medium,s.passes,e.neutral_probability,e.latent_quality,"
        "(SELECT count(*) FROM blind_marks m WHERE m.case_id=s.case_id AND m.strip_code=s.strip_code) AS marks "
        "FROM wipe_strips s LEFT JOIN wipe_estimates e USING(case_id,strip_code) WHERE s.case_id=%s ORDER BY s.strip_code",
        (item,),
    ).fetchall()
    row["reviewer_offsets"] = conn.execute(
        "SELECT judge,offset_logit FROM reviewer_offsets WHERE case_id=%s ORDER BY judge", (item,),
    ).fetchall()
    row["cabinet"] = conn.execute("SELECT * FROM cabinet_receipts WHERE case_id=%s", (item,)).fetchone()
    return row


def evidence(conn, item):
    strips = conn.execute("SELECT * FROM wipe_strips WHERE case_id=%s ORDER BY strip_code", (item,)).fetchall()
    marks = conn.execute(
        "SELECT strip_code,judge,ordinal FROM blind_marks WHERE case_id=%s ORDER BY strip_code,judge", (item,),
    ).fetchall()
    judges = [row["code"] for row in conn.execute("SELECT code FROM scoring_panels ORDER BY code")]
    return strips, marks, judges
