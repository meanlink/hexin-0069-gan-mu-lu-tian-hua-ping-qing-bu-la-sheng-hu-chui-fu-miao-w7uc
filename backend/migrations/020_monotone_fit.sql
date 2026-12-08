CREATE TABLE sag_examples (
    ref text PRIMARY KEY,
    span_cm smallint NOT NULL CHECK (span_cm BETWEEN 80 AND 200),
    fabric_g smallint NOT NULL CHECK (fabric_g BETWEEN 50 AND 180),
    droop_mm numeric(6,2) NOT NULL CHECK (droop_mm BETWEEN 0 AND 200)
);
CREATE TABLE sag_curves (
    layout_id bigint PRIMARY KEY REFERENCES traced_datums(layout_id),
    sample_count smallint NOT NULL CHECK (sample_count >= 24),
    sample_digest char(64) NOT NULL,
    predicted_mm numeric(8,4) NOT NULL CHECK (predicted_mm >= 0),
    neighboring_weights jsonb NOT NULL
);
