ALTER TABLE gaswise.base_collection_jobs ADD COLUMN lease_generation bigint NOT NULL DEFAULT 0;
ALTER TABLE gaswise.discovery_patrol ADD COLUMN lease_generation bigint NOT NULL DEFAULT 0;
