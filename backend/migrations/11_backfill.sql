CREATE TABLE IF NOT EXISTS backfill_orders (
    code VARCHAR(24) PRIMARY KEY,
    shift VARCHAR(150) NOT NULL,
    state VARCHAR(12) NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'closed', 'expired')),
    priority DOUBLE PRECISION,
    claimed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ,
    CHECK (
        (state = 'open' AND closed_at IS NULL) OR
        (state = 'closed' AND closed_at IS NOT NULL) OR
        (state = 'expired' AND closed_at IS NULL)
    )
);
-- 一班最多领一段：同一班次在途补录单不超过一张。
CREATE UNIQUE INDEX IF NOT EXISTS backfill_one_open_per_shift
    ON backfill_orders(shift) WHERE state = 'open';

CREATE TABLE IF NOT EXISTS backfill_hours (
    order_code VARCHAR(24) NOT NULL REFERENCES backfill_orders(code),
    hour TIMESTAMPTZ NOT NULL,
    filled_at TIMESTAMPTZ,
    returned_at TIMESTAMPTZ,
    PRIMARY KEY (order_code, hour),
    CHECK (filled_at IS NULL OR returned_at IS NULL)
);
-- 同一整点最多派给一班：在途（未补未退）整点全库唯一。
CREATE UNIQUE INDEX IF NOT EXISTS backfill_live_hour
    ON backfill_hours(hour) WHERE filled_at IS NULL AND returned_at IS NULL;
