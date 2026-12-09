CREATE TABLE IF NOT EXISTS imaging_jobs (
 run_id TEXT PRIMARY KEY, signature TEXT NOT NULL, status TEXT NOT NULL, started REAL NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS imaging_contents (
 id INTEGER PRIMARY KEY, encoded BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS imaging_versions (
 id INTEGER PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, parent_id INTEGER,
 case_id TEXT NOT NULL, task_id TEXT NOT NULL, method_id TEXT NOT NULL, plane TEXT NOT NULL,
 coverage TEXT NOT NULL, metadata TEXT NOT NULL, signature TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 0, completed INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS imaging_history (
 version_id INTEGER NOT NULL REFERENCES imaging_versions(id), revision INTEGER NOT NULL,
 content_id INTEGER REFERENCES imaging_contents(id), edit_id TEXT UNIQUE NOT NULL, plane TEXT,
 slice_index INTEGER, label_value INTEGER, action TEXT NOT NULL, delta TEXT, created_at TEXT NOT NULL,
 PRIMARY KEY (version_id,revision)
);
CREATE INDEX IF NOT EXISTS imaging_edits_by_content ON imaging_history(content_id) WHERE action='edit';
CREATE TABLE IF NOT EXISTS imaging_previews (
 id TEXT PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES imaging_versions(id),
 revision INTEGER NOT NULL, context TEXT NOT NULL, result TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS imaging_receipts (
 request_id TEXT PRIMARY KEY, signature TEXT NOT NULL, result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS imaging_private_datasets (
 task_id TEXT PRIMARY KEY, name TEXT NOT NULL, series TEXT NOT NULL, labels_json TEXT NOT NULL, region TEXT,
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS imaging_versions_by_case ON imaging_versions(case_id,task_id,id DESC);
