-- Old canonical ids remain readable without changing historical observations.
CREATE TABLE gaswise.station_aliases (
    alias_id text PRIMARY KEY CHECK (alias_id <> ''),
    canonical_id text NOT NULL CHECK (canonical_id <> '' AND canonical_id <> alias_id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX station_aliases_canonical ON gaswise.station_aliases(canonical_id);
