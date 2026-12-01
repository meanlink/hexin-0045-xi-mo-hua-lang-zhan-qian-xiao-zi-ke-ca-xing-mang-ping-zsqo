CREATE TABLE wipe_cases (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_ref text NOT NULL UNIQUE,
    face_code text NOT NULL REFERENCES gallery_faces,
    started_by bigint NOT NULL REFERENCES users,
    job_id bigint UNIQUE REFERENCES jobs,
    state text NOT NULL DEFAULT 'collecting'
        CHECK (state IN ('collecting','queued','recheck','reusable','rejected','stocked','issued')),
    model_digest text,
    hold_reason text
);
CREATE UNIQUE INDEX one_active_return_per_face ON wipe_cases(face_code)
    WHERE state IN ('collecting','queued','recheck','reusable','stocked');
CREATE TABLE wipe_strips (
    case_id bigint NOT NULL REFERENCES wipe_cases,
    strip_code text NOT NULL,
    medium text NOT NULL CHECK (medium IN ('chalk','dry')),
    passes integer NOT NULL CHECK (passes BETWEEN 1 AND 5),
    PRIMARY KEY (case_id,strip_code)
);
CREATE TABLE blind_marks (
    case_id bigint NOT NULL,
    strip_code text NOT NULL,
    judge text NOT NULL REFERENCES scoring_panels,
    ordinal integer NOT NULL CHECK (ordinal BETWEEN 1 AND 4),
    PRIMARY KEY (case_id,strip_code,judge),
    FOREIGN KEY (case_id,strip_code) REFERENCES wipe_strips
);
