CREATE TABLE IF NOT EXISTS collab_users (
    user_id             TEXT PRIMARY KEY NOT NULL,
    username            TEXT NOT NULL UNIQUE,
    display_name        TEXT NOT NULL,
    role                TEXT NOT NULL CHECK (role IN ('student', 'reviewer', 'doctor')),
    is_admin            INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    password_salt       BLOB NOT NULL CHECK (length(password_salt) = 16),
    password_hash       BLOB NOT NULL CHECK (length(password_hash) = 32),
    password_iterations INTEGER NOT NULL CHECK (password_iterations > 0)
);

-- UTC Unix seconds. Only the digest of an opaque bearer token is persisted.
CREATE TABLE IF NOT EXISTS collab_sessions (
    token_hash BLOB PRIMARY KEY NOT NULL CHECK (length(token_hash) = 32),
    user_id    TEXT NOT NULL REFERENCES collab_users(user_id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_collab_sessions_expiry ON collab_sessions(expires_at);
