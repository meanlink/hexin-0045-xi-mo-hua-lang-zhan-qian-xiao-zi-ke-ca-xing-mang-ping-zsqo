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
    row["recheck_hold"] = active_hold(conn, item)
    return row


def active_hold(conn, item):
    return conn.execute(
        "SELECT h.id,h.recheck_id,h.cabinet_slot,h.outcome,h.hold_reason,h.evidence,h.created_at,h.decided_at,"
        "r.judge AS excluded_judge FROM judge_recheck_holds h "
        "JOIN judge_rechecks r ON r.id=h.recheck_id "
        "WHERE h.case_id=%s AND h.outcome IN ('held','fit_failed') ORDER BY h.id DESC LIMIT 1",
        (item,),
    ).fetchone()


def evidence(conn, item, excluded_judge=None):
    strips = conn.execute("SELECT * FROM wipe_strips WHERE case_id=%s ORDER BY strip_code", (item,)).fetchall()
    if excluded_judge:
        marks = conn.execute(
            "SELECT strip_code,judge,ordinal FROM blind_marks "
            "WHERE case_id=%s AND judge <> %s ORDER BY strip_code,judge",
            (item, excluded_judge),
        ).fetchall()
        judges = [row["code"] for row in conn.execute(
            "SELECT code FROM scoring_panels WHERE code <> %s ORDER BY code", (excluded_judge,),
        )]
    else:
        marks = conn.execute(
            "SELECT strip_code,judge,ordinal FROM blind_marks WHERE case_id=%s ORDER BY strip_code,judge", (item,),
        ).fetchall()
        judges = [row["code"] for row in conn.execute("SELECT code FROM scoring_panels ORDER BY code")]
    return strips, marks, judges
