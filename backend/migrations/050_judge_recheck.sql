-- Judge recheck: a panel member is suspected of reversing the ordinal scale.
-- Their calibration rows and blind marks are excluded while held faces are re-judged.
ALTER TABLE wipe_cases ADD COLUMN excluded_judge text REFERENCES scoring_panels;

ALTER TABLE cabinet_receipts ADD COLUMN released_at timestamptz;
ALTER TABLE cabinet_receipts ADD COLUMN release_reason text;
DROP INDEX IF EXISTS one_face_per_cabinet_slot;
CREATE UNIQUE INDEX one_face_per_cabinet_slot ON cabinet_receipts(cabinet_slot) WHERE issued_at IS NULL AND released_at IS NULL;

CREATE TABLE judge_rechecks (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    judge text NOT NULL REFERENCES scoring_panels,
    requested_by bigint NOT NULL REFERENCES users,
    note text NOT NULL,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','completed')),
    registered_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz
);
-- Only one open recheck per panel member; registration races are settled here.
CREATE UNIQUE INDEX one_open_recheck_per_judge ON judge_rechecks(judge) WHERE status='open';

CREATE TABLE judge_recheck_holds (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recheck_id bigint NOT NULL REFERENCES judge_rechecks,
    case_id bigint NOT NULL REFERENCES wipe_cases,
    cabinet_slot text NOT NULL,
    outcome text NOT NULL DEFAULT 'held'
        CHECK (outcome IN ('held','retained','vacated','fit_failed')),
    hold_reason text,
    evidence jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    decided_at timestamptz
);
-- One live hold per case, but a re-decided row stays in history via its outcome.
CREATE UNIQUE INDEX one_open_hold_per_case
    ON judge_recheck_holds(case_id) WHERE outcome IN ('held','fit_failed');
CREATE INDEX recheck_holds_by_recheck ON judge_recheck_holds(recheck_id);
