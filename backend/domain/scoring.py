from domain import marks, materials, ordinal, reviews


def evaluate(conn, case_id):
    row = reviews.case(conn, case_id, lock=True)
    if row["state"] != "queued":
        return {"state": row["state"], "processed": False}
    strips, observations, judges = reviews.evidence(conn, case_id)
    coverage, reason = marks.coverage(strips, observations, judges)
    if reason:
        return recheck(conn, case_id, reason, coverage)
    history = materials.history(conn)
    if len(history) < 60:
        return recheck(conn, case_id, "calibration_needs_more_panel_history", coverage)
    try:
        beta, limits, digest = ordinal.learn(history, judges)
    except ValueError as error:
        return recheck(conn, case_id, str(error), coverage)
    surface = materials.face(conn, row["face_code"])["surface"]
    estimates = []
    for strip in strips:
        relevant = [mark for mark in observations if mark["strip_code"] == strip["strip_code"]]
        quality, probability = ordinal.estimate({**strip, "surface": surface}, relevant, judges, beta, limits)
        estimates.append((case_id, strip["strip_code"], probability, quality))
    offsets = {judge: round(float(beta[index + 4]), 6) for index, judge in enumerate(judges)}
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO wipe_estimates(case_id,strip_code,neutral_probability,latent_quality) VALUES (%s,%s,%s,%s)",
            estimates,
        )
        cursor.executemany(
            "INSERT INTO reviewer_offsets(case_id,judge,offset_logit) VALUES (%s,%s,%s)",
            [(case_id, judge, value) for judge, value in offsets.items()],
        )
    state = "reusable" if all(item[2] >= 0.65 for item in estimates) else "rejected"
    conn.execute("UPDATE wipe_cases SET state=%s,model_digest=%s WHERE id=%s", (state, digest, case_id))
    return {"state": state, "digest": digest, "method": "Many-facet cumulative ordinal logistic model",
            "observations": len(history), "panel_coverage": coverage, "offsets": offsets,
            "strip_probabilities": {strip_code: probability for _, strip_code, probability, _ in estimates}}


def recheck(conn, case_id, reason, coverage):
    conn.execute("UPDATE wipe_cases SET state='recheck',hold_reason=%s WHERE id=%s", (reason, case_id))
    return {"state": "recheck", "reason": reason, "panel_coverage": coverage}
