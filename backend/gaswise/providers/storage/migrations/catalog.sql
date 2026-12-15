-- PostgreSQL 16 fingerprint inputs for adopting an unversioned installation.
SELECT c.relname AS name, string_agg(a.attname || ':' || format_type(a.atttypid,a.atttypmod)
       || CASE WHEN a.attnotnull THEN '!' ELSE '' END, ',' ORDER BY a.attname) AS columns,
       ARRAY(SELECT pg_get_constraintdef(k.oid) FROM pg_constraint k
             WHERE k.conrelid=c.oid AND k.contype IN ('p','u','f') ORDER BY 1) AS keys
FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid
WHERE c.relnamespace='gaswise'::regnamespace AND c.relkind='r'
      AND a.attnum>0 AND NOT a.attisdropped AND c.relname <> 'schema_migrations'
GROUP BY c.oid, c.relname ORDER BY c.relname
