-- 一班四十块画屏的复描名额与批量签发链。
-- 每班 40 块画屏排完，只有 12 块占用现场复描名额；其余按当班预报签发。
-- 签发值相对现场复核的批次平均差不得超过 3 mm；单屏差超过 4 mm 判为超限，
-- 必须进入复描名单，否则不得签发。所有排队/名额/签发记录可断点续跑、幂等重放。

CREATE TABLE screen_shifts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE,
    title text NOT NULL CHECK (length(title) BETWEEN 3 AND 80),
    shift_date date NOT NULL DEFAULT CURRENT_DATE,
    screen_count integer NOT NULL DEFAULT 40 CHECK (screen_count BETWEEN 0 AND 500),
    recheck_quota integer NOT NULL DEFAULT 12 CHECK (recheck_quota BETWEEN 1 AND 500),
    mean_limit_mm numeric(6,2) NOT NULL DEFAULT 3.00 CHECK (mean_limit_mm > 0),
    screen_limit_mm numeric(6,2) NOT NULL DEFAULT 4.00 CHECK (screen_limit_mm > 0),
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'planned', 'scheduling', 'completed', 'failed')),
    is_current boolean NOT NULL DEFAULT false,
    plan_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    sort_elapsed_ms numeric(12,3),
    mean_abs_diff_mm numeric(8,3),
    forecast_mean_abs_diff_mm numeric(8,3),
    max_abs_diff_mm numeric(8,3),
    within_mean_limit boolean,
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);

-- 同一时刻只保留一个“本班”。
CREATE UNIQUE INDEX screen_shifts_one_current ON screen_shifts((1)) WHERE is_current;
CREATE INDEX screen_shifts_date ON screen_shifts(shift_date, id DESC);

-- 每块画屏在一班中的当班预报与现场复核量测（示范数据对 40 块均给出复核真值）。
CREATE TABLE shift_screens (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_id bigint NOT NULL REFERENCES screen_shifts(id) ON DELETE CASCADE,
    screen_code text NOT NULL,
    title text,
    fabric_g smallint NOT NULL CHECK (fabric_g BETWEEN 50 AND 180),
    span_cm smallint NOT NULL CHECK (span_cm BETWEEN 80 AND 200),
    forecast_ref text NOT NULL DEFAULT 'FCST-V1',
    forecast_mm numeric(8,3) NOT NULL CHECK (forecast_mm BETWEEN 0 AND 200),
    recheck_mm numeric(8,3) CHECK (recheck_mm IS NULL OR recheck_mm BETWEEN 0 AND 200),
    risk_score numeric(12,4) NOT NULL DEFAULT 0,
    gap_mm numeric(8,3) CHECK (gap_mm IS NULL OR gap_mm >= 0),
    rank_position integer CHECK (rank_position IS NULL OR rank_position >= 1),
    selected boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'ranked', 'recheck_scheduled', 'rechecked', 'issued', 'blocked')),
    issued_mm numeric(8,3) CHECK (issued_mm IS NULL OR issued_mm BETWEEN 0 AND 200),
    issue_basis text CHECK (issue_basis IS NULL OR issue_basis IN ('forecast', 'recheck')),
    issuance_id bigint,
    processed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_id, screen_code)
);

CREATE INDEX shift_screens_shift_rank ON shift_screens(shift_id, rank_position);
CREATE INDEX shift_screens_shift_status ON shift_screens(shift_id, status);
CREATE INDEX shift_screens_shift_selected ON shift_screens(shift_id, selected);

-- 当班预报的版本台账：已签发记录冻结当时版本，后续重跑预报不得改写旧版。
CREATE TABLE screen_forecast_versions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_id bigint NOT NULL REFERENCES screen_shifts(id) ON DELETE CASCADE,
    screen_code text NOT NULL,
    version text NOT NULL,
    forecast_mm numeric(8,3) NOT NULL CHECK (forecast_mm BETWEEN 0 AND 200),
    source text NOT NULL DEFAULT 'shift-forecast',
    created_by text REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_id, screen_code, version)
);

-- 本班复描名单（按复描排序名次排列）。一块屏一班只占一个名额，重跑幂等不重复占额。
CREATE TABLE shift_rechecks (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_id bigint NOT NULL REFERENCES screen_shifts(id) ON DELETE CASCADE,
    screen_id bigint NOT NULL REFERENCES shift_screens(id) ON DELETE CASCADE,
    screen_code text NOT NULL,
    position integer NOT NULL CHECK (position >= 1),
    status text NOT NULL DEFAULT 'listed'
        CHECK (status IN ('listed', 'measured', 'done')),
    recheck_mm numeric(8,3) CHECK (recheck_mm IS NULL OR recheck_mm BETWEEN 0 AND 200),
    measured_by text REFERENCES users(username),
    measured_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_id, screen_id),
    UNIQUE (shift_id, position)
);

CREATE INDEX shift_rechecks_shift_position ON shift_rechecks(shift_id, position);

-- 签发记录：一块屏一班一条；signed 为按预报/复描值签发，blocked 为超限拒签留痕。
CREATE TABLE screen_issuances (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_id bigint NOT NULL REFERENCES screen_shifts(id) ON DELETE CASCADE,
    screen_id bigint NOT NULL REFERENCES shift_screens(id) ON DELETE CASCADE,
    screen_code text NOT NULL,
    seq integer NOT NULL CHECK (seq >= 1),
    status text NOT NULL DEFAULT 'signed' CHECK (status IN ('signed', 'blocked')),
    issued_mm numeric(8,3) CHECK (issued_mm IS NULL OR issued_mm BETWEEN 0 AND 200),
    basis text CHECK (basis IS NULL OR basis IN ('forecast', 'recheck')),
    forecast_ref text NOT NULL,
    forecast_mm_snapshot numeric(8,3) NOT NULL CHECK (forecast_mm_snapshot BETWEEN 0 AND 200),
    recheck_mm_snapshot numeric(8,3),
    gap_mm numeric(8,3),
    block_reason text,
    idem_key text,
    signed_by text NOT NULL REFERENCES users(username),
    signed_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status = 'blocked' OR issued_mm IS NOT NULL)
);

CREATE UNIQUE INDEX screen_issuances_screen ON screen_issuances(shift_id, screen_id);
CREATE UNIQUE INDEX screen_issuances_seq ON screen_issuances(shift_id, seq);
CREATE INDEX screen_issuances_shift ON screen_issuances(shift_id, id);

-- 带业务幂等键的整班重跑回执；无键的断点续跑直接依赖上面的逐屏唯一约束。
CREATE TABLE shift_run_receipts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_id bigint NOT NULL REFERENCES screen_shifts(id) ON DELETE CASCADE,
    run_key text NOT NULL,
    receipt jsonb NOT NULL,
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_id, run_key)
);
