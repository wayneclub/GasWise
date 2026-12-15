-- Older images can still start against warm_queries. Never replay old request bodies.
CREATE TABLE gaswise.warm_cells (
    key text PRIMARY KEY CHECK(length(key)=64),
    source text NOT NULL CHECK(source IN ('gasbuddy','maps','waze')),
    descriptor text NOT NULL CHECK (length(descriptor) <= 512),
    request_cost integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_requested_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now()+interval '14 days',
    next_due timestamptz NOT NULL,
    lease_owner text,
    lease_until timestamptz,
    lease_generation bigint NOT NULL DEFAULT 0,
    last_attempt_at timestamptz,
    last_success_at timestamptz,
    last_error text
);
CREATE INDEX warm_cells_due ON gaswise.warm_cells(next_due,source);
CREATE INDEX warm_cells_expiry ON gaswise.warm_cells(expires_at);
DELETE FROM gaswise.warm_queries;
