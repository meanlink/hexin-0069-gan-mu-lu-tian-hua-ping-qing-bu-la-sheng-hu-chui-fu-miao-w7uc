CREATE TABLE painted_spans (
    code text PRIMARY KEY,
    setting text NOT NULL,
    fabric_g smallint NOT NULL CHECK (fabric_g BETWEEN 50 AND 180),
    flat_limit_mm numeric(6,2) NOT NULL CHECK (flat_limit_mm > 0)
);
CREATE TABLE peg_layouts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    span_code text NOT NULL REFERENCES painted_spans(code),
    revision smallint NOT NULL CHECK (revision >= 1),
    left_cm smallint NOT NULL CHECK (left_cm BETWEEN 0 AND 250),
    right_cm smallint NOT NULL CHECK (right_cm BETWEEN 0 AND 250),
    active boolean NOT NULL DEFAULT true,
    set_by text NOT NULL REFERENCES users(username),
    CHECK (right_cm-left_cm BETWEEN 80 AND 200),
    UNIQUE (span_code,revision)
);
CREATE UNIQUE INDEX live_peg_layout ON peg_layouts(span_code) WHERE active;
CREATE TABLE traced_datums (
    layout_id bigint PRIMARY KEY REFERENCES peg_layouts(id),
    sketch_ref text NOT NULL UNIQUE,
    left_mm numeric(6,2) NOT NULL CHECK (left_mm BETWEEN 0 AND 200),
    right_mm numeric(6,2) NOT NULL CHECK (right_mm BETWEEN 0 AND 200),
    traced_by text NOT NULL REFERENCES users(username),
    UNIQUE (layout_id,sketch_ref),
    CHECK (abs(left_mm-right_mm)<=4)
);
