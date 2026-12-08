-- 智溯医影 SQLite 数据库结构（幂等创建）
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS annotation_requests (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES annotation_runs(id));
CREATE TABLE IF NOT EXISTS annotation_revisions (
    draft_id INTEGER PRIMARY KEY REFERENCES label_versions(id),
    base_id INTEGER NOT NULL REFERENCES label_versions(id),
    request_id TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS annotation_coverage (
    label_version_id INTEGER NOT NULL REFERENCES label_versions(id), slice_index INTEGER NOT NULL,
    PRIMARY KEY(label_version_id,slice_index)
);
CREATE TABLE IF NOT EXISTS model_inferences (
    id INTEGER PRIMARY KEY AUTOINCREMENT, label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
    slice_index INTEGER NOT NULL, metadata_json TEXT NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS annotation_runs (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    instruction TEXT NOT NULL,
    method TEXT NOT NULL,
    status TEXT NOT NULL,
    label_version_id INTEGER REFERENCES label_versions(id),
    steps_json TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 病例及影像元数据（一条记录 = 数据集中的一个影像文件，不等于一位受试者）
CREATE TABLE IF NOT EXISTS cases (
    case_id        TEXT PRIMARY KEY,
    image_file     TEXT NOT NULL,
    label_file     TEXT NOT NULL,
    split          TEXT NOT NULL CHECK (split IN ('reference', 'practice', 'eval')),
    modality       TEXT NOT NULL,
    shape_json     TEXT NOT NULL,
    spacing_json   TEXT NOT NULL,
    orig_axcodes   TEXT NOT NULL,
    canon_axcodes  TEXT NOT NULL,
    affine_json    TEXT NOT NULL,
    p_low          REAL NOT NULL,
    p_high         REAL NOT NULL,
    subject_id     TEXT,                -- 无法可靠恢复时为 NULL
    created_at     TEXT NOT NULL,
    dataset_id     TEXT NOT NULL DEFAULT 'msd_task04_hippocampus'  -- 所属数据集（旧库由 db.migrate 补列）
);

-- 切片（每个病例在主切面上的全部切片）
CREATE TABLE IF NOT EXISTS slices (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id        TEXT NOT NULL REFERENCES cases(case_id),
    plane          TEXT NOT NULL,
    slice_index    INTEGER NOT NULL,
    height         INTEGER NOT NULL,
    width          INTEGER NOT NULL,
    fg_area_px     INTEGER NOT NULL,
    anterior_px    INTEGER NOT NULL,
    posterior_px   INTEGER NOT NULL,
    qualifies      INTEGER NOT NULL,     -- 是否满足题库/参考库筛选规则
    is_target      INTEGER NOT NULL,     -- 是否被选为练习目标切片
    UNIQUE (case_id, plane, slice_index)
);

-- 标签及版本
CREATE TABLE IF NOT EXISTS label_versions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id        TEXT NOT NULL REFERENCES cases(case_id),
    plane          TEXT NOT NULL,
    source         TEXT NOT NULL CHECK (source IN ('dataset_gt', 'auto_candidate', 'reviewed_label')),
    version        INTEGER NOT NULL,
    review_status  TEXT NOT NULL CHECK (review_status IN ('verified', 'pending', 'approved', 'rejected')),
    method         TEXT NOT NULL,
    parent_id      INTEGER REFERENCES label_versions(id),
    storage        TEXT NOT NULL CHECK (storage IN ('case_npz', 'db_slices')),
    notes          TEXT NOT NULL DEFAULT '',
    created_by     TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    UNIQUE (case_id, plane, source, version)
);

-- 非数据集来源标签的逐切片掩膜（zlib 压缩的 uint8）
CREATE TABLE IF NOT EXISTS label_slices (
    label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
    slice_index      INTEGER NOT NULL,
    height           INTEGER NOT NULL,
    width            INTEGER NOT NULL,
    mask             BLOB NOT NULL,
    PRIMARY KEY (label_version_id, slice_index)
);

-- 候选标签审核记录
CREATE TABLE IF NOT EXISTS label_reviews (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
    action           TEXT NOT NULL CHECK (action IN ('import', 'generate', 'edit', 'approve', 'reject', 'set_answer')),
    actor            TEXT NOT NULL,
    note             TEXT NOT NULL DEFAULT '',
    at               TEXT NOT NULL
);

-- 题目
CREATE TABLE IF NOT EXISTS exercises (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id                 TEXT NOT NULL REFERENCES cases(case_id),
    plane                   TEXT NOT NULL,
    target                  TEXT NOT NULL,
    mode                    TEXT NOT NULL CHECK (mode IN ('practice', 'exam')),
    target_slices_json      TEXT NOT NULL,
    answer_label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
    status                  TEXT NOT NULL CHECK (status IN ('draft', 'published', 'disabled')),
    title                   TEXT NOT NULL,
    instructions            TEXT NOT NULL,
    teaching_note           TEXT NOT NULL,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL,
    UNIQUE (case_id, plane, target, mode)
);

-- 作答记录（一次尝试）
CREATE TABLE IF NOT EXISTS attempts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise_id             INTEGER NOT NULL REFERENCES exercises(id),
    user_id                 TEXT NOT NULL,
    attempt_no              INTEGER NOT NULL,
    mode                    TEXT NOT NULL,
    status                  TEXT NOT NULL CHECK (status IN ('in_progress', 'submitted')),
    answer_label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
    started_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL,
    submitted_at            TEXT
);

-- 学生掩膜（草稿与最终提交，每切片一行）
CREATE TABLE IF NOT EXISTS attempt_masks (
    attempt_id   INTEGER NOT NULL REFERENCES attempts(id),
    slice_index  INTEGER NOT NULL,
    height       INTEGER NOT NULL,
    width        INTEGER NOT NULL,
    mask         BLOB NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (attempt_id, slice_index)
);

-- 提示使用记录
CREATE TABLE IF NOT EXISTS hint_usages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id   INTEGER NOT NULL REFERENCES attempts(id),
    level        INTEGER NOT NULL CHECK (level IN (1, 2, 3)),
    slice_index  INTEGER,
    detail_json  TEXT NOT NULL DEFAULT '{}',
    used_at      TEXT NOT NULL
);

-- 评分结果
CREATE TABLE IF NOT EXISTS scores (
    attempt_id       INTEGER PRIMARY KEY REFERENCES attempts(id),
    label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
    dice             REAL NOT NULL,
    iou              REAL NOT NULL,
    pred_area_mm2    REAL NOT NULL,
    gt_area_mm2      REAL NOT NULL,
    area_diff_mm2    REAL NOT NULL,
    missed_fraction  REAL NOT NULL,
    extra_fraction   REAL NOT NULL,
    max_hint_level   INTEGER NOT NULL,
    summary_json     TEXT NOT NULL,
    per_slice_json   TEXT NOT NULL,
    feedback_json    TEXT NOT NULL,
    scored_at        TEXT NOT NULL
);

-- 错题与收藏
CREATE TABLE IF NOT EXISTS bookmarks (
    exercise_id  INTEGER NOT NULL REFERENCES exercises(id),
    user_id      TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('favorite', 'mistake')),
    note         TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    PRIMARY KEY (exercise_id, user_id, kind)
);

-- 检索索引登记（特征向量存放在 data/derived/retrieval/features.npy）
CREATE TABLE IF NOT EXISTS retrieval_index (
    row_id       INTEGER PRIMARY KEY,
    case_id      TEXT NOT NULL REFERENCES cases(case_id),
    plane        TEXT NOT NULL,
    slice_index  INTEGER NOT NULL,
    method_id    TEXT NOT NULL,
    built_at     TEXT NOT NULL,
    dataset_row  INTEGER                -- 在所属数据集检索索引中的行号
);

-- 数据导入运行记录
CREATE TABLE IF NOT EXISTS import_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL,
    finished_at  TEXT NOT NULL,
    report_json  TEXT NOT NULL,
    dataset_id   TEXT NOT NULL DEFAULT 'msd_task04_hippocampus'
);

-- 通过教师接口注册的数据集导入配置（随源码发布的配置见 config/catalog.json 与 config/datasets/）
CREATE TABLE IF NOT EXISTS dataset_specs (
    id             TEXT PRIMARY KEY,
    spec_json      TEXT NOT NULL,
    region         TEXT,
    organ          TEXT,
    organ_en       TEXT,
    accent         TEXT,
    description    TEXT,
    registered_by  TEXT NOT NULL,
    registered_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_attempts_ex ON attempts(exercise_id, user_id);
CREATE INDEX IF NOT EXISTS idx_slices_case ON slices(case_id, plane);
CREATE INDEX IF NOT EXISTS idx_hints_attempt ON hint_usages(attempt_id);

CREATE TABLE IF NOT EXISTS model_volumes (
  label_version_id INTEGER PRIMARY KEY REFERENCES label_versions(id),
  labels_npz BLOB NOT NULL,
  metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS atlas_reference_pairs (
    image_sha TEXT NOT NULL,
    labels_sha TEXT NOT NULL,
    arrays_npz BLOB NOT NULL,
    PRIMARY KEY(image_sha, labels_sha)
);
CREATE TABLE IF NOT EXISTS multiclass_edits (
    label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
    slice_index INTEGER NOT NULL,
    labels BLOB NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(label_version_id, slice_index)
);

CREATE TABLE IF NOT EXISTS review_queue (
 label_version_id INTEGER NOT NULL REFERENCES label_versions(id),
 slice_index INTEGER NOT NULL, label_value INTEGER NOT NULL,
 reason TEXT NOT NULL, priority REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 PRIMARY KEY(label_version_id,slice_index,label_value)
);

CREATE TABLE IF NOT EXISTS annotation_resume (
    label_version_id INTEGER PRIMARY KEY REFERENCES label_versions(id),
    slice_index INTEGER NOT NULL,
    label_value INTEGER
);

-- Local connection history. data/ is excluded from version control.
CREATE TABLE IF NOT EXISTS assistant_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_selection (
    id INTEGER PRIMARY KEY CHECK(id=1),
    mode TEXT NOT NULL CHECK(mode IN ('local','llm')),
    profile_id INTEGER REFERENCES assistant_profiles(id)
);
