-- Extracted from coscreen/search_strategy.py at 0ae5c73, schema marker 1.

CREATE TABLE IF NOT EXISTS search_strategies (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  title         TEXT NOT NULL,
  database      TEXT NOT NULL,
  query_text    TEXT NOT NULL,
  syntax_note   TEXT NOT NULL DEFAULT '',
  url           TEXT NOT NULL DEFAULT '',
  status        TEXT NOT NULL DEFAULT 'draft',
  version       INTEGER NOT NULL DEFAULT 1,
  prev_id       INTEGER,
  snapshot_id   INTEGER,
  source        TEXT NOT NULL DEFAULT 'manual',
  subscribe     INTEGER NOT NULL DEFAULT 0,
  last_check_at TEXT NOT NULL DEFAULT '',
  last_count    INTEGER,
  last_run_date TEXT NOT NULL DEFAULT '',
  legacy_fingerprint TEXT NOT NULL DEFAULT '',
  hit_count     INTEGER,
  hit_source    TEXT NOT NULL DEFAULT '',
  hit_at        TEXT NOT NULL DEFAULT '',
  executed_at   TEXT NOT NULL DEFAULT '',
  note          TEXT NOT NULL DEFAULT '',
  created_by    TEXT NOT NULL DEFAULT '',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS search_strategy_snapshots (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  pico_json      TEXT NOT NULL,
  strategies_json TEXT NOT NULL,
  counts_json    TEXT NOT NULL DEFAULT '{}',
  counts_source  TEXT NOT NULL DEFAULT '',
  content_sha256 TEXT NOT NULL,
  is_current     INTEGER NOT NULL DEFAULT 0,
  note           TEXT NOT NULL DEFAULT '',
  created_by     TEXT NOT NULL DEFAULT '',
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS search_strategy_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS search_strategy_migrations (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  source         TEXT NOT NULL,
  rows_before    INTEGER NOT NULL,
  rows_migrated  INTEGER NOT NULL,
  rows_after     INTEGER NOT NULL,
  backup_path    TEXT NOT NULL DEFAULT '',
  backup_sha256  TEXT NOT NULL DEFAULT '',
  source_sha256  TEXT NOT NULL DEFAULT '',
  migrated_at    TEXT NOT NULL,
  detail_json    TEXT NOT NULL DEFAULT '{}'
);


DROP TRIGGER IF EXISTS search_strategy_snapshots_no_content_update;
CREATE TRIGGER search_strategy_snapshots_no_content_update
BEFORE UPDATE OF pico_json, strategies_json, content_sha256, created_by, created_at, note
ON search_strategy_snapshots
BEGIN
  SELECT RAISE(ABORT, 'snapshot_immutable');
END;
CREATE TRIGGER IF NOT EXISTS search_strategy_snapshots_no_delete
BEFORE DELETE ON search_strategy_snapshots
BEGIN
  SELECT RAISE(ABORT, 'snapshot_immutable');
END;
DROP TRIGGER IF EXISTS search_strategies_no_locked_content_update;
CREATE TRIGGER search_strategies_no_locked_content_update
BEFORE UPDATE OF title, database, query_text, syntax_note, url, source, snapshot_id,
  created_by, created_at, hit_count, hit_source, hit_at, executed_at, version,
  prev_id, note
ON search_strategies
WHEN OLD.status IN ('final', 'historical')
BEGIN
  SELECT RAISE(ABORT, 'strategy_immutable');
END;
CREATE TRIGGER IF NOT EXISTS search_strategies_no_locked_delete
BEFORE DELETE ON search_strategies
WHEN OLD.status IN ('final', 'historical')
BEGIN
  SELECT RAISE(ABORT, 'strategy_locked');
END;
CREATE TRIGGER IF NOT EXISTS search_strategies_no_status_rollback
BEFORE UPDATE OF status
ON search_strategies
WHEN OLD.status IN ('final', 'historical') AND NEW.status = 'draft'
BEGIN
  SELECT RAISE(ABORT, 'strategy_locked');
END;

INSERT INTO search_strategy_meta(key,value) VALUES('schema_version','1');
