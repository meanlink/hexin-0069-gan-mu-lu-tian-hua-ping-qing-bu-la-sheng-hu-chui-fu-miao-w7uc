CREATE TABLE flatness_checks (
    layout_id bigint PRIMARY KEY REFERENCES sag_curves(layout_id),
    sketch_ref text NOT NULL,
    quarter_mm numeric(6,2) NOT NULL CHECK (quarter_mm BETWEEN 0 AND 200),
    center_mm numeric(6,2) NOT NULL CHECK (center_mm BETWEEN 0 AND 200),
    three_quarter_mm numeric(6,2) NOT NULL CHECK (three_quarter_mm BETWEEN 0 AND 200),
    result text NOT NULL CHECK (result IN ('reposition','flat_mock')),
    operator text NOT NULL REFERENCES users(username),
    FOREIGN KEY (layout_id,sketch_ref) REFERENCES traced_datums(layout_id,sketch_ref)
);
CREATE TABLE layout_handoffs (
    layout_id bigint PRIMARY KEY REFERENCES flatness_checks(layout_id),
    signed_by text NOT NULL REFERENCES users(username),
    signed_at timestamptz NOT NULL DEFAULT now()
);
