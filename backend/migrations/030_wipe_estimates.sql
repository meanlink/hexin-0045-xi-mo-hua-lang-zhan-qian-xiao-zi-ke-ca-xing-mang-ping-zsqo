CREATE TABLE wipe_estimates (
    case_id bigint NOT NULL,
    strip_code text NOT NULL,
    neutral_probability double precision NOT NULL CHECK (neutral_probability BETWEEN 0 AND 1),
    latent_quality double precision NOT NULL,
    PRIMARY KEY (case_id,strip_code),
    FOREIGN KEY (case_id,strip_code) REFERENCES wipe_strips
);
CREATE TABLE reviewer_offsets (
    case_id bigint NOT NULL REFERENCES wipe_cases,
    judge text NOT NULL REFERENCES scoring_panels,
    offset_logit double precision NOT NULL,
    PRIMARY KEY (case_id,judge)
);
