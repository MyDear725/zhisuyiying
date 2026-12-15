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

CREATE TABLE IF NOT EXISTS imaging_infant_samples (
 case_id TEXT PRIMARY KEY REFERENCES cases(case_id) ON DELETE CASCADE,
 age_months INTEGER NOT NULL CHECK (typeof(age_months)='integer' AND age_months BETWEEN 6 AND 24),
 sequence TEXT NOT NULL CHECK (sequence='T1')
);

-- Each published round is an immutable snapshot. A failed attempt can be resubmitted.
CREATE TABLE IF NOT EXISTS imaging_learning (
 id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, age_group TEXT NOT NULL, base_sha TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES imaging_versions(id), source_revision INTEGER NOT NULL,
 source_case TEXT NOT NULL, source_sha TEXT NOT NULL, next_case TEXT, next_id INTEGER REFERENCES imaging_versions(id),
 parent_id INTEGER REFERENCES imaging_learning(id), generation INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','training','predicting','published','failed')),
 created_at TEXT NOT NULL, expires REAL NOT NULL, reason TEXT, head BLOB, head_sha TEXT, memory BLOB, receipt TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS learning_one_active ON imaging_learning(task_id,age_group)
 WHERE status IN ('queued','training','predicting');
CREATE UNIQUE INDEX IF NOT EXISTS learning_once ON imaging_learning(task_id,source_case)
 WHERE status='published';
CREATE INDEX IF NOT EXISTS learning_by_source ON imaging_learning(source_id,id DESC);
