-- B01–03: annotations stay in imaging_versions / imaging_history. No medical data is copied here.
CREATE TABLE IF NOT EXISTS collab_projects (
    project_id TEXT PRIMARY KEY, name TEXT NOT NULL, dataset_id TEXT NOT NULL,
    task_id TEXT NOT NULL, method_id TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES collab_users(user_id), created_at TEXT NOT NULL
);
-- Explicit administrator opt-in. Absence means local processing only.
CREATE TABLE IF NOT EXISTS collab_vision_projects (
    project_id TEXT PRIMARY KEY REFERENCES collab_projects(project_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS collab_members (
    project_id TEXT NOT NULL REFERENCES collab_projects(project_id),
    user_id TEXT NOT NULL REFERENCES collab_users(user_id),
    PRIMARY KEY(project_id, user_id)
);
CREATE INDEX IF NOT EXISTS collab_members_by_user ON collab_members(user_id,project_id);

CREATE TABLE IF NOT EXISTS collab_assignments (
    assignment_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES collab_projects(project_id),
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    student_id TEXT NOT NULL, reviewer_id TEXT NOT NULL, doctor_id TEXT NOT NULL,
    owner_id TEXT NOT NULL REFERENCES collab_users(user_id),
    state TEXT NOT NULL DEFAULT 'assigned' CHECK(state IN ('assigned','annotating','in_review')),
    lock_version INTEGER NOT NULL DEFAULT 0,
    label_version_id INTEGER UNIQUE REFERENCES imaging_versions(id),
    resume TEXT, created_by TEXT NOT NULL REFERENCES collab_users(user_id), created_at TEXT NOT NULL,
    UNIQUE(project_id, case_id),
    FOREIGN KEY (project_id, student_id) REFERENCES collab_members(project_id, user_id),
    FOREIGN KEY (project_id, reviewer_id) REFERENCES collab_members(project_id, user_id),
    FOREIGN KEY (project_id, doctor_id) REFERENCES collab_members(project_id, user_id),
    CHECK(student_id != reviewer_id AND student_id != doctor_id AND reviewer_id != doctor_id)
);
CREATE INDEX IF NOT EXISTS collab_inbox ON collab_assignments(owner_id,state);
CREATE TABLE IF NOT EXISTS collab_runs (
    run_id TEXT PRIMARY KEY, assignment_id TEXT NOT NULL REFERENCES collab_assignments(assignment_id),
    user_id TEXT NOT NULL REFERENCES collab_users(user_id), method_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','ready','failed')),
    reason TEXT NOT NULL DEFAULT '', started REAL NOT NULL,
    label_version_id INTEGER REFERENCES imaging_versions(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS collab_active_run ON collab_runs(assignment_id)
    WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS collab_notes (
    note_id TEXT PRIMARY KEY, assignment_id TEXT NOT NULL REFERENCES collab_assignments(assignment_id),
    author_id TEXT NOT NULL REFERENCES collab_users(user_id), kind TEXT NOT NULL, body TEXT NOT NULL,
    location TEXT NOT NULL, label_version_id INTEGER NOT NULL, revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(label_version_id,revision) REFERENCES imaging_history(version_id,revision)
);
CREATE INDEX IF NOT EXISTS collab_notes_by_assignment ON collab_notes(assignment_id);
CREATE TABLE IF NOT EXISTS collab_snapshots (
    snapshot_id TEXT PRIMARY KEY, assignment_id TEXT NOT NULL REFERENCES collab_assignments(assignment_id),
    actor_id TEXT NOT NULL REFERENCES collab_users(user_id), stage TEXT NOT NULL,
    label_version_id INTEGER NOT NULL, revision INTEGER NOT NULL, created_at TEXT NOT NULL,
    parent_snapshot_id TEXT REFERENCES collab_snapshots(snapshot_id),
    active_seconds INTEGER NOT NULL CHECK(active_seconds >= 0),
    FOREIGN KEY(label_version_id,revision) REFERENCES imaging_history(version_id,revision)
);
CREATE INDEX IF NOT EXISTS collab_snapshots_by_assignment ON collab_snapshots(assignment_id);
-- A second review can have the same revision. Bind draft notes to the handoff
-- that opened the round, and expose only those actually attached to a return.
CREATE TABLE IF NOT EXISTS collab_return_notes (
    note_id TEXT PRIMARY KEY REFERENCES collab_notes(note_id),
    reviewer_snapshot_id TEXT NOT NULL REFERENCES collab_snapshots(snapshot_id),
    return_snapshot_id TEXT REFERENCES collab_snapshots(snapshot_id)
);
CREATE TABLE IF NOT EXISTS collab_receipts (
    user_id TEXT NOT NULL REFERENCES collab_users(user_id), request_id TEXT NOT NULL,
    signature TEXT NOT NULL, result TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(user_id,request_id)
);
