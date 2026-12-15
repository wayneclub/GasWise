-- Walk the primary key in bounded batches. The migration and its ledger entry
-- commit together, so a malformed descriptor leaves no partial updates.
DO $$
DECLARE
    last_key text := '';
    next_key text;
BEGIN
    LOOP
        SELECT max(key) INTO next_key FROM (
            SELECT key FROM gaswise.warm_queries WHERE key > last_key ORDER BY key LIMIT 500
        ) batch;
        EXIT WHEN next_key IS NULL;
        WITH costs AS (
            SELECT key, CASE source
                WHEN 'gasbuddy' THEN 1+COALESCE((substring(raw_key FROM position('{' IN raw_key))::jsonb->>'max_pages')::int,1)
                WHEN 'maps' THEN 1+COALESCE((substring(raw_key FROM position('{' IN raw_key))::jsonb->>'detail_limit')::int,0)
                WHEN 'waze' THEN 3 ELSE 1 END AS cost
            FROM gaswise.warm_queries WHERE key > last_key AND key <= next_key
        )
        UPDATE gaswise.warm_queries w SET request_cost=c.cost FROM costs c
        WHERE w.key=c.key AND w.request_cost IS DISTINCT FROM c.cost;
        last_key := next_key;
    END LOOP;
END $$;
