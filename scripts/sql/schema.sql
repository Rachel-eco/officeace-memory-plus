-- ============================================================
-- OfficeAce Memory Plus (OAMP) - Database Schema
-- Referencing TencentDB Agent Memory's 4-layer architecture
-- Adapted for OfficeAce's SQLite + FTS5 environment
-- ============================================================

-- L0: Raw Conversations (auto-captured)
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,           -- OfficeAce session ID
    role TEXT NOT NULL,                 -- 'user' | 'assistant' | 'system'
    content TEXT NOT NULL,              -- Raw message content
    timestamp REAL NOT NULL,            -- Unix timestamp
    token_count INTEGER DEFAULT 0,      -- Estimated token count
    metadata TEXT DEFAULT '{}',         -- JSON: {tool_calls, files, skills}
    created_at DATETIME DEFAULT (datetime('now', 'localtime'))
);

-- L1: Atomic Facts (distilled from conversations)
CREATE TABLE IF NOT EXISTS atoms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_conv_id INTEGER,            -- FK to conversations.id
    type TEXT NOT NULL,                 -- 'episodic' | 'instruction' | 'semantic' | 'preference'
    category TEXT DEFAULT 'general',    -- 'work' | 'project' | 'skill' | 'preference' | 'decision' | 'error_fix' | 'general'
    subject TEXT NOT NULL,              -- What this fact is about (short, <100 chars)
    content TEXT NOT NULL,              -- The actual fact (1-3 sentences)
    confidence REAL DEFAULT 1.0,        -- 0.0-1.0, how confident we are
    importance REAL DEFAULT 0.5,        -- 0.0-1.0, how important (affects retention)
    source TEXT DEFAULT 'distillation', -- 'distillation' | 'manual' | 'import'
    tags TEXT DEFAULT '[]',             -- JSON array of tags
    created_at DATETIME DEFAULT (datetime('now', 'localtime')),
    last_accessed_at DATETIME DEFAULT (datetime('now', 'localtime')),
    access_count INTEGER DEFAULT 0,
    expires_at DATETIME,               -- NULL = never expires
    FOREIGN KEY (source_conv_id) REFERENCES conversations(id)
);

-- L2: Scenario Experiences (clustered from atoms)
CREATE TABLE IF NOT EXISTS scenarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,                -- Scenario title (e.g., "Wiki YAML修复流程")
    summary TEXT NOT NULL,              -- 2-5 sentence summary
    category TEXT DEFAULT 'general',    -- Same categories as atoms
    atom_ids TEXT DEFAULT '[]',         -- JSON array of atom IDs in this scenario
    lessons TEXT DEFAULT '[]',          -- JSON array of lesson strings
    patterns TEXT DEFAULT '[]',         -- JSON array of pattern strings
    tags TEXT DEFAULT '[]',             -- JSON array of tags
    created_at DATETIME DEFAULT (datetime('now', 'localtime')),
    updated_at DATETIME DEFAULT (datetime('now', 'localtime')),
    last_accessed_at DATETIME DEFAULT (datetime('now', 'localtime')),
    access_count INTEGER DEFAULT 0
);

-- L3: User Persona (long-term profile)
CREATE TABLE IF NOT EXISTS persona (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,           -- e.g., 'writing_preference', 'work_style'
    value TEXT NOT NULL,                -- The persona trait value
    source TEXT DEFAULT 'accumulated',  -- 'accumulated' | 'explicit' | 'inferred'
    confidence REAL DEFAULT 0.8,
    updated_at DATETIME DEFAULT (datetime('now', 'localtime'))
);

-- Memory Operations Log (for debugging and audit)
CREATE TABLE IF NOT EXISTS operations_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation TEXT NOT NULL,            -- 'capture' | 'distill_l1' | 'distill_l2' | 'distill_l3' | 'search' | 'decay'
    details TEXT DEFAULT '{}',          -- JSON details
    duration_ms INTEGER,                -- Operation duration in milliseconds
    created_at DATETIME DEFAULT (datetime('now', 'localtime'))
);

-- ============================================================
-- FTS5 Full-Text Search Indexes
-- ============================================================

-- L1 Atoms FTS index
CREATE VIRTUAL TABLE IF NOT EXISTS atoms_fts USING fts5(
    subject,
    content,
    tags,
    category,
    content='atoms',
    content_rowid='id',
    tokenize='unicode61'
);

-- Triggers to keep FTS in sync with atoms table
CREATE TRIGGER IF NOT EXISTS atoms_ai AFTER INSERT ON atoms BEGIN
    INSERT INTO atoms_fts(rowid, subject, content, tags, category)
    VALUES (new.id, new.subject, new.content, new.tags, new.category);
END;

CREATE TRIGGER IF NOT EXISTS atoms_ad AFTER DELETE ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, subject, content, tags, category)
    VALUES ('delete', old.id, old.subject, old.content, old.tags, old.category);
END;

CREATE TRIGGER IF NOT EXISTS atoms_au AFTER UPDATE ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, subject, content, tags, category)
    VALUES ('delete', old.id, old.subject, old.content, old.tags, old.category);
    INSERT INTO atoms_fts(rowid, subject, content, tags, category)
    VALUES (new.id, new.subject, new.content, new.tags, new.category);
END;

-- L2 Scenarios FTS index
CREATE VIRTUAL TABLE IF NOT EXISTS scenarios_fts USING fts5(
    title,
    summary,
    lessons,
    patterns,
    tags,
    category,
    content='scenarios',
    content_rowid='id',
    tokenize='unicode61'
);

-- Triggers to keep FTS in sync with scenarios table
CREATE TRIGGER IF NOT EXISTS scenarios_ai AFTER INSERT ON scenarios BEGIN
    INSERT INTO scenarios_fts(rowid, title, summary, lessons, patterns, tags, category)
    VALUES (new.id, new.title, new.summary, new.lessons, new.patterns, new.tags, new.category);
END;

CREATE TRIGGER IF NOT EXISTS scenarios_ad AFTER DELETE ON scenarios BEGIN
    INSERT INTO scenarios_fts(scenarios_fts, rowid, title, summary, lessons, patterns, tags, category)
    VALUES ('delete', old.id, old.title, old.summary, old.lessons, old.patterns, old.tags, old.category);
END;

CREATE TRIGGER IF NOT EXISTS scenarios_au AFTER UPDATE ON scenarios BEGIN
    INSERT INTO scenarios_fts(scenarios_fts, rowid, title, summary, lessons, patterns, tags, category)
    VALUES ('delete', old.id, old.title, old.summary, old.lessons, old.patterns, old.tags, old.category);
    INSERT INTO scenarios_fts(rowid, title, summary, lessons, patterns, tags, category)
    VALUES (new.id, new.title, new.summary, new.lessons, new.patterns, new.tags, new.category);
END;

-- ============================================================
-- Useful Views
-- ============================================================

-- Recent atoms with access stats
CREATE VIEW IF NOT EXISTS v_recent_atoms AS
SELECT
    a.id, a.type, a.category, a.subject, a.content,
    a.confidence, a.importance, a.access_count,
    a.created_at, a.last_accessed_at,
    julianday('now', 'localtime') - julianday(a.last_accessed_at) AS days_since_access
FROM atoms a
ORDER BY a.created_at DESC;

-- Atom categories summary
CREATE VIEW IF NOT EXISTS v_atom_stats AS
SELECT
    category,
    type,
    COUNT(*) AS total,
    AVG(confidence) AS avg_confidence,
    AVG(importance) AS avg_importance,
    SUM(access_count) AS total_accesses
FROM atoms
GROUP BY category, type;
