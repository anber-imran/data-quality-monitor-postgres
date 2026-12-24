CREATE TABLE IF NOT EXISTS scans (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    feed text NOT NULL,
    batch text NOT NULL,
    fingerprint text NOT NULL,
    checked_at timestamptz NOT NULL,
    report jsonb NOT NULL,
    accepted boolean GENERATED ALWAYS AS (report->'alerts' = '[]'::jsonb) STORED,
    UNIQUE (feed, batch)
);
CREATE INDEX IF NOT EXISTS recent_good ON scans(feed, id DESC) WHERE accepted;
CREATE TABLE IF NOT EXISTS records (
    scan_id bigint REFERENCES scans(id) ON DELETE CASCADE,
    ordinal integer NOT NULL,
    cells jsonb NOT NULL,
    errors text[] NOT NULL,
    PRIMARY KEY (scan_id, ordinal)
);
CREATE OR REPLACE VIEW quarantine AS
    SELECT feed, batch, ordinal, errors, cells
    FROM scans JOIN records ON scans.id = records.scan_id
    WHERE cardinality(errors) > 0;
CREATE OR REPLACE VIEW trusted AS
    WITH current_good AS (
        SELECT DISTINCT ON (feed) feed, batch, id, report
        FROM scans WHERE accepted ORDER BY feed, id DESC
    )
    SELECT feed, batch, trim(cells->>0) AS attempt_id, trim(cells->>1) AS learner_id,
           (cells->>2)::integer AS score, (cells->>3)::timestamptz AS submitted_at,
           now() - (report->>'latest')::timestamptz > interval '60 minutes' AS expired
    FROM current_good JOIN records ON current_good.id = records.scan_id;
