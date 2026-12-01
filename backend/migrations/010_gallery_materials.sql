CREATE TABLE gallery_faces (
    code text PRIMARY KEY,
    surface text NOT NULL CHECK (surface IN ('matte','laminate','coated')),
    label text NOT NULL
);
CREATE TABLE scoring_panels (
    code text PRIMARY KEY,
    bench_label text NOT NULL
);
CREATE TABLE wipe_calibration (
    reference text PRIMARY KEY,
    surface text NOT NULL CHECK (surface IN ('matte','laminate','coated')),
    medium text NOT NULL CHECK (medium IN ('chalk','dry')),
    passes integer NOT NULL CHECK (passes BETWEEN 1 AND 5),
    judge text NOT NULL REFERENCES scoring_panels,
    ordinal integer NOT NULL CHECK (ordinal BETWEEN 1 AND 4)
);
