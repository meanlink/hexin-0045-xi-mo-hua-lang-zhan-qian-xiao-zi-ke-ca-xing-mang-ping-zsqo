CREATE TABLE cabinet_receipts (
    case_id bigint PRIMARY KEY REFERENCES wipe_cases,
    cabinet_slot text NOT NULL,
    verifier bigint NOT NULL REFERENCES users,
    note text NOT NULL,
    booked_at timestamptz NOT NULL DEFAULT now(),
    issued_by bigint REFERENCES users,
    issued_at timestamptz,
    display_ref text,
    CHECK ((issued_at IS NOT NULL) = (issued_by IS NOT NULL AND display_ref IS NOT NULL))
);
CREATE UNIQUE INDEX one_face_per_cabinet_slot ON cabinet_receipts(cabinet_slot) WHERE issued_at IS NULL;
