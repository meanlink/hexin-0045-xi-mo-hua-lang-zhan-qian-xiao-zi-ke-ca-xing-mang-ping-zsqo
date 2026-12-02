from domain import marks, materials, ordinal, rechecks, reviews


def evaluate(conn, case_id):
    row = reviews.case(conn, case_id, lock=True)
    if row["state"] != "queued":
        return {"state": row["state"], "processed": False}

    excluded = row["excluded_judge"]
    hold = rechecks.active_hold_row(conn, case_id) if excluded else None
    strips, observations, judges = reviews.evidence(conn, case_id, excluded)
    panel_coverage, reason = marks.coverage(strips, observations, judges)

    if reason:
        if hold is not None:
            return vacate_hold(conn, case_id, hold, rechecks.VACATE_COVERAGE,
                               {"panel_coverage": panel_coverage, "excluded_judge": excluded})
        return recheck(conn, case_id, reason, panel_coverage)

    history = materials.history(conn, excluded)
    if len(history) < 60:
        if hold is not None:
            # Re-fitting data is thin; the slot stays locked and the score can be retried.
            return fit_failed(conn, case_id, hold, "calibration_needs_more_panel_history",
                              {"observations": len(history), "excluded_judge": excluded})
        return recheck(conn, case_id, "calibration_needs_more_panel_history", panel_coverage)

    try:
        beta, limits, digest = ordinal.learn(history, judges)
    except ValueError as error:
        if hold is not None:
            return fit_failed(conn, case_id, hold, str(error),
                              {"panel_coverage": panel_coverage, "excluded_judge": excluded})
        return recheck(conn, case_id, str(error), panel_coverage)

    surface = materials.face(conn, row["face_code"])["surface"]
    estimates = []
    for strip in strips:
        relevant = [mark for mark in observations if mark["strip_code"] == strip["strip_code"]]
        quality, probability = ordinal.estimate({**strip, "surface": surface}, relevant, judges, beta, limits)
        estimates.append((case_id, strip["strip_code"], probability, quality))
    offsets = {judge: round(float(beta[index + 4]), 6) for index, judge in enumerate(judges)}

    # Re-scoring replaces the previous verdict; the prior estimates stay queryable through
    # audit history until overwritten here, while the receipt keeps the original booking.
    conn.execute("DELETE FROM wipe_estimates WHERE case_id=%s", (case_id,))
    conn.execute("DELETE FROM reviewer_offsets WHERE case_id=%s", (case_id,))
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO wipe_estimates(case_id,strip_code,neutral_probability,latent_quality) VALUES (%s,%s,%s,%s)",
            estimates,
        )
        cursor.executemany(
            "INSERT INTO reviewer_offsets(case_id,judge,offset_logit) VALUES (%s,%s,%s)",
            [(case_id, judge, value) for judge, value in offsets.items()],
        )

    passed = all(item[2] >= 0.65 for item in estimates)
    strip_probabilities = {strip_code: probability for _, strip_code, probability, _ in estimates}
    evidence = {"strip_probabilities": strip_probabilities, "threshold": 0.65,
                "panel_coverage": panel_coverage, "excluded_judge": excluded, "model_digest": digest}
    # The fit succeeded, so record its digest once for both the hold and normal paths.
    conn.execute("UPDATE wipe_cases SET model_digest=%s WHERE id=%s", (digest, case_id))

    if hold is not None:
        if passed:
            rechecks.retain(conn, case_id, hold, evidence)
            outcome = "retained"
        else:
            rechecks.vacate(conn, case_id, hold, rechecks.VACATE_THRESHOLD, evidence)
            outcome = "vacated"
        return {"state": outcome, "digest": digest, "method": "Many-facet cumulative ordinal logistic model",
                "observations": len(history), "panel_coverage": panel_coverage, "offsets": offsets,
                "strip_probabilities": strip_probabilities, "excluded_judge": excluded}

    state = "reusable" if passed else "rejected"
    conn.execute("UPDATE wipe_cases SET state=%s WHERE id=%s", (state, case_id))
    return {"state": state, "digest": digest, "method": "Many-facet cumulative ordinal logistic model",
            "observations": len(history), "panel_coverage": panel_coverage, "offsets": offsets,
            "strip_probabilities": strip_probabilities}


def vacate_hold(conn, case_id, hold, reason, evidence):
    rechecks.vacate(conn, case_id, hold, reason, evidence)
    return {"state": "vacated", "reason": reason, **evidence}


def fit_failed(conn, case_id, hold, reason, evidence):
    rechecks.mark_fit_failed(conn, case_id, hold, reason, evidence)
    return {"state": "fit_failed", "reason": reason, "retryable": True, **evidence}


def recheck(conn, case_id, reason, coverage):
    conn.execute("UPDATE wipe_cases SET state='recheck',hold_reason=%s WHERE id=%s", (reason, case_id))
    return {"state": "recheck", "reason": reason, "panel_coverage": coverage}
