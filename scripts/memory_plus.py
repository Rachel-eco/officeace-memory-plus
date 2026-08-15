# AI生成
#!/usr/bin/env python3
"""
OfficeAce Memory Plus (OAMP) - Core Engine
===========================================
Four-layer memory system adapted from TencentDB Agent Memory architecture.
Designed for OfficeAce's SQLite + FTS5 environment.

Layers:
  L0 - Conversations: Raw message capture
  L1 - Atoms: Distilled atomic facts (episodic/instruction/semantic/preference)
  L2 - Scenarios: Clustered experiences and patterns
  L3 - Persona: Long-term user profile

Usage:
  from memory_plus import MemoryPlus
  mp = MemoryPlus(db_path="path/to/memory.db")
  mp.capture_conversation(session_id, role, content)
  mp.search("wiki yaml")  # BM25 search across L1+L2
"""

import sqlite3
import json
import time
import re
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple


class MemoryPlus:
    """Core memory engine with 4-layer progressive architecture."""

    # Default budgets for layered retrieval (in characters)
    DEFAULT_BUDGETS = {
        'L3': 500,    # Persona: small, high-priority
        'L2': 1500,   # Scenarios: moderate
        'L1': 2000,   # Atoms: largest budget
    }

    # Time decay half-lives in days
    DECAY_HALFLIFE = {
        'episodic': 30,     # Events fade faster
        'instruction': 180, # Instructions persist longer
        'semantic': 365,    # Facts persist longest
        'preference': 9999, # Preferences don't decay
    }

    def __init__(self, db_path: str, memory_md_path: Optional[str] = None):
        """
        Initialize MemoryPlus.

        Args:
            db_path: Path to SQLite database file
            memory_md_path: Optional path to MEMORY.md for L3 hot data sync
        """
        self.db_path = db_path
        self.memory_md_path = memory_md_path
        self._ensure_db()

    def _ensure_db(self):
        """Ensure database exists with proper schema."""
        schema_path = Path(__file__).parent / 'sql' / 'schema.sql'
        conn = self._get_conn()

        # Check if tables exist
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='atoms'"
        )
        if cur.fetchone() is None:
            # Initialize schema
            if schema_path.exists():
                schema_sql = schema_path.read_text(encoding='utf-8')
            else:
                # Inline minimal schema for standalone use
                schema_sql = self._get_inline_schema()
            conn.executescript(schema_sql)
            conn.commit()
        conn.close()

    def _get_conn(self) -> sqlite3.Connection:
        """Get a database connection with proper settings."""
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        return conn

    def _get_inline_schema(self) -> str:
        """Minimal inline schema for standalone deployment."""
        return """
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL, role TEXT NOT NULL,
            content TEXT NOT NULL, timestamp REAL NOT NULL,
            token_count INTEGER DEFAULT 0, metadata TEXT DEFAULT '{}',
            created_at DATETIME DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS atoms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_conv_id INTEGER, type TEXT NOT NULL,
            category TEXT DEFAULT 'general', subject TEXT NOT NULL,
            content TEXT NOT NULL, confidence REAL DEFAULT 1.0,
            importance REAL DEFAULT 0.5, source TEXT DEFAULT 'distillation',
            tags TEXT DEFAULT '[]',
            created_at DATETIME DEFAULT (datetime('now','localtime')),
            last_accessed_at DATETIME DEFAULT (datetime('now','localtime')),
            access_count INTEGER DEFAULT 0, expires_at DATETIME
        );
        CREATE TABLE IF NOT EXISTS scenarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL, summary TEXT NOT NULL,
            category TEXT DEFAULT 'general', atom_ids TEXT DEFAULT '[]',
            lessons TEXT DEFAULT '[]', patterns TEXT DEFAULT '[]',
            tags TEXT DEFAULT '[]',
            created_at DATETIME DEFAULT (datetime('now','localtime')),
            updated_at DATETIME DEFAULT (datetime('now','localtime')),
            last_accessed_at DATETIME DEFAULT (datetime('now','localtime')),
            access_count INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS persona (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL UNIQUE, value TEXT NOT NULL,
            source TEXT DEFAULT 'accumulated', confidence REAL DEFAULT 0.8,
            updated_at DATETIME DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS operations_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            operation TEXT NOT NULL, details TEXT DEFAULT '{}',
            duration_ms INTEGER,
            created_at DATETIME DEFAULT (datetime('now','localtime'))
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS atoms_fts USING fts5(
            subject, content, tags, category,
            content='atoms', content_rowid='id', tokenize='unicode61'
        );
        CREATE TRIGGER IF NOT EXISTS atoms_ai AFTER INSERT ON atoms BEGIN
            INSERT INTO atoms_fts(rowid,subject,content,tags,category)
            VALUES(new.id,new.subject,new.content,new.tags,new.category);
        END;
        CREATE TRIGGER IF NOT EXISTS atoms_ad AFTER DELETE ON atoms BEGIN
            INSERT INTO atoms_fts(atoms_fts,rowid,subject,content,tags,category)
            VALUES('delete',old.id,old.subject,old.content,old.tags,old.category);
        END;
        CREATE TRIGGER IF NOT EXISTS atoms_au AFTER UPDATE ON atoms BEGIN
            INSERT INTO atoms_fts(atoms_fts,rowid,subject,content,tags,category)
            VALUES('delete',old.id,old.subject,old.content,old.tags,old.category);
            INSERT INTO atoms_fts(rowid,subject,content,tags,category)
            VALUES(new.id,new.subject,new.content,new.tags,new.category);
        END;
        CREATE VIRTUAL TABLE IF NOT EXISTS scenarios_fts USING fts5(
            title,summary,lessons,patterns,tags,category,
            content='scenarios',content_rowid='id',tokenize='unicode61'
        );
        CREATE TRIGGER IF NOT EXISTS scenarios_ai AFTER INSERT ON scenarios BEGIN
            INSERT INTO scenarios_fts(rowid,title,summary,lessons,patterns,tags,category)
            VALUES(new.id,new.summary,new.lessons,new.patterns,new.tags,new.category);
        END;
        CREATE TRIGGER IF NOT EXISTS scenarios_ad AFTER DELETE ON scenarios BEGIN
            INSERT INTO scenarios_fts(scenarios_fts,rowid,title,summary,lessons,patterns,tags,category)
            VALUES('delete',old.id,old.summary,old.lessons,old.patterns,old.tags,old.category);
        END;
        """

    # ================================================================
    # L0: Conversation Capture
    # ================================================================

    def capture_conversation(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: Optional[Dict] = None,
        token_count: int = 0
    ) -> int:
        """
        Capture a conversation turn (L0).

        Args:
            session_id: OfficeAce session identifier
            role: 'user', 'assistant', or 'system'
            content: Raw message content
            metadata: Optional dict (tool_calls, files, skills, etc.)
            token_count: Estimated token count

        Returns:
            Inserted row ID
        """
        conn = self._get_conn()
        try:
            cur = conn.execute(
                """INSERT INTO conversations
                   (session_id, role, content, timestamp, token_count, metadata)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (session_id, role, content, time.time(), token_count,
                 json.dumps(metadata or {}, ensure_ascii=False))
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def capture_batch(self, messages: List[Dict]) -> List[int]:
        """
        Batch capture conversation turns.

        Args:
            messages: List of dicts with keys: session_id, role, content,
                     metadata (optional), token_count (optional)

        Returns:
            List of inserted row IDs
        """
        conn = self._get_conn()
        ids = []
        try:
            for msg in messages:
                cur = conn.execute(
                    """INSERT INTO conversations
                       (session_id, role, content, timestamp, token_count, metadata)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (msg['session_id'], msg['role'], msg['content'],
                     msg.get('timestamp', time.time()),
                     msg.get('token_count', 0),
                     json.dumps(msg.get('metadata', {}), ensure_ascii=False))
                )
                ids.append(cur.lastrowid)
            conn.commit()
            return ids
        finally:
            conn.close()

    # ================================================================
    # L1: Atom Management
    # ================================================================

    def add_atom(
        self,
        type: str,
        subject: str,
        content: str,
        category: str = 'general',
        confidence: float = 1.0,
        importance: float = 0.5,
        source: str = 'distillation',
        tags: Optional[List[str]] = None,
        source_conv_id: Optional[int] = None,
        expires_at: Optional[str] = None
    ) -> int:
        """
        Add an atomic fact (L1).

        Args:
            type: 'episodic' | 'instruction' | 'semantic' | 'preference'
            subject: Short description (<100 chars)
            content: The actual fact (1-3 sentences)
            category: 'work' | 'project' | 'skill' | 'preference' | 'decision' | 'error_fix' | 'general'
            confidence: 0.0-1.0
            importance: 0.0-1.0
            source: 'distillation' | 'manual' | 'import'
            tags: List of tag strings
            source_conv_id: Optional FK to source conversation
            expires_at: Optional ISO datetime string

        Returns:
            Inserted row ID
        """
        conn = self._get_conn()
        try:
            cur = conn.execute(
                """INSERT INTO atoms
                   (source_conv_id, type, category, subject, content,
                    confidence, importance, source, tags, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (source_conv_id, type, category, subject, content,
                 confidence, importance, source,
                 json.dumps(tags or [], ensure_ascii=False), expires_at)
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def add_atoms_batch(self, atoms: List[Dict]) -> List[int]:
        """Batch add atoms. Each dict must have: type, subject, content."""
        conn = self._get_conn()
        ids = []
        try:
            for a in atoms:
                cur = conn.execute(
                    """INSERT INTO atoms
                       (source_conv_id, type, category, subject, content,
                        confidence, importance, source, tags, expires_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (a.get('source_conv_id'), a['type'],
                     a.get('category', 'general'), a['subject'], a['content'],
                     a.get('confidence', 1.0), a.get('importance', 0.5),
                     a.get('source', 'distillation'),
                     json.dumps(a.get('tags', []), ensure_ascii=False),
                     a.get('expires_at'))
                )
                ids.append(cur.lastrowid)
            conn.commit()
            return ids
        finally:
            conn.close()

    # ================================================================
    # L2: Scenario Management
    # ================================================================

    def add_scenario(
        self,
        title: str,
        summary: str,
        category: str = 'general',
        atom_ids: Optional[List[int]] = None,
        lessons: Optional[List[str]] = None,
        patterns: Optional[List[str]] = None,
        tags: Optional[List[str]] = None
    ) -> int:
        """Add a scenario experience (L2)."""
        conn = self._get_conn()
        try:
            cur = conn.execute(
                """INSERT INTO scenarios
                   (title, summary, category, atom_ids, lessons, patterns, tags)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (title, summary, category,
                 json.dumps(atom_ids or [], ensure_ascii=False),
                 json.dumps(lessons or [], ensure_ascii=False),
                 json.dumps(patterns or [], ensure_ascii=False),
                 json.dumps(tags or [], ensure_ascii=False))
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    # ================================================================
    # L3: Persona Management
    # ================================================================

    def set_persona(self, key: str, value: str, source: str = 'accumulated',
                    confidence: float = 0.8) -> int:
        """Set or update a persona trait (L3). Uses UPSERT."""
        conn = self._get_conn()
        try:
            cur = conn.execute(
                """INSERT INTO persona (key, value, source, confidence, updated_at)
                   VALUES (?, ?, ?, ?, datetime('now','localtime'))
                   ON CONFLICT(key) DO UPDATE SET
                       value=excluded.value,
                       source=excluded.source,
                       confidence=excluded.confidence,
                       updated_at=datetime('now','localtime')""",
                (key, value, source, confidence)
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def get_persona(self, key: str) -> Optional[str]:
        """Get a persona trait value."""
        conn = self._get_conn()
        try:
            cur = conn.execute("SELECT value FROM persona WHERE key=?", (key,))
            row = cur.fetchone()
            return row['value'] if row else None
        finally:
            conn.close()

    def get_all_persona(self) -> Dict[str, str]:
        """Get all persona traits as a dict."""
        conn = self._get_conn()
        try:
            cur = conn.execute("SELECT key, value FROM persona ORDER BY key")
            return {row['key']: row['value'] for row in cur.fetchall()}
        finally:
            conn.close()

    # ================================================================
    # Search & Retrieval
    # ================================================================

    def search(
        self,
        query: str,
        layers: Optional[List[str]] = None,
        budgets: Optional[Dict[str, int]] = None,
        category: Optional[str] = None,
        type_filter: Optional[str] = None,
        min_confidence: float = 0.0,
        max_results: int = 20,
        time_decay: bool = True
    ) -> Dict[str, Any]:
        """
        Layered search across memory with budget control.

        Args:
            query: Search query string
            layers: Which layers to search ['L1', 'L2', 'L3']. Default: all.
            budgets: Character budget per layer. Default: DEFAULT_BUDGETS.
            category: Filter by category
            type_filter: Filter by type (for L1 atoms)
            min_confidence: Minimum confidence threshold
            max_results: Maximum results per layer
            time_decay: Apply time-based relevance decay

        Returns:
            Dict with 'results' (list), 'total_chars', 'layers_searched'
        """
        if layers is None:
            layers = ['L3', 'L2', 'L1']
        if budgets is None:
            budgets = self.DEFAULT_BUDGETS.copy()

        results = []
        total_chars = 0

        conn = self._get_conn()
        try:
            # L3: Persona (always returned if matched)
            if 'L3' in layers:
                persona = self._search_l3(conn, query, budgets.get('L3', 500))
                if persona:
                    results.append({'layer': 'L3', 'type': 'persona', 'items': persona})
                    total_chars += sum(len(p['value']) for p in persona)

            # L2: Scenarios (FTS5)
            if 'L2' in layers and total_chars < sum(budgets.values()):
                budget = budgets.get('L2', 1500)
                scenarios = self._search_l2(
                    conn, query, budget, category, min_confidence, max_results, time_decay
                )
                if scenarios:
                    results.append({'layer': 'L2', 'type': 'scenarios', 'items': scenarios})
                    total_chars += sum(len(s['summary']) for s in scenarios)

            # L1: Atoms (FTS5)
            if 'L1' in layers and total_chars < sum(budgets.values()):
                budget = budgets.get('L1', 2000)
                atoms = self._search_l1(
                    conn, query, budget, category, type_filter,
                    min_confidence, max_results, time_decay
                )
                if atoms:
                    results.append({'layer': 'L1', 'type': 'atoms', 'items': atoms})
                    total_chars += sum(len(a['content']) for a in atoms)

            return {
                'results': results,
                'total_chars': total_chars,
                'layers_searched': layers,
                'query': query
            }
        finally:
            conn.close()

    def _search_l3(self, conn, query: str, budget: int) -> List[Dict]:
        """Search L3 persona traits."""
        items = []
        chars = 0
        cur = conn.execute(
            "SELECT key, value, confidence FROM persona ORDER BY confidence DESC"
        )
        q_lower = query.lower()
        for row in cur.fetchall():
            # Simple keyword match for persona
            if q_lower in row['key'].lower() or q_lower in row['value'].lower():
                items.append({'key': row['key'], 'value': row['value'],
                              'confidence': row['confidence']})
                chars += len(row['value'])
                if chars >= budget:
                    break
        return items

    def _search_l2(self, conn, query: str, budget: int,
                   category: Optional[str], min_confidence: float,
                   max_results: int, time_decay: bool) -> List[Dict]:
        """Search L2 scenarios using FTS5."""
        items = []
        chars = 0

        # FTS5 search with BM25 ranking
        fts_query = self._escape_fts(query)
        sql = """
            SELECT s.id, s.title, s.summary, s.category, s.lessons,
                   s.patterns, s.tags, s.access_count,
                   s.last_accessed_at,
                   rank AS score
            FROM scenarios s
            JOIN scenarios_fts fts ON fts.rowid = s.id
            WHERE scenarios_fts MATCH ?
        """
        params = [fts_query]

        if category:
            sql += " AND s.category = ?"
            params.append(category)

        sql += " ORDER BY rank LIMIT ?"
        params.append(max_results)

        try:
            cur = conn.execute(sql, params)
            for row in cur.fetchall():
                score = -row['score'] if row['score'] else 0  # BM25 rank is negative
                if time_decay:
                    score *= self._time_decay_factor(row['last_accessed_at'], 180)

                items.append({
                    'id': row['id'], 'title': row['title'],
                    'summary': row['summary'], 'category': row['category'],
                    'lessons': json.loads(row['lessons']),
                    'patterns': json.loads(row['patterns']),
                    'tags': json.loads(row['tags']),
                    'score': round(score, 4)
                })
                chars += len(row['summary'])
                if chars >= budget:
                    break
        except sqlite3.OperationalError:
            pass  # FTS query syntax error, return empty

        
        # LIKE fallback for CJK characters (unicode61 does not segment Chinese)
        if not items and self._has_cjk(query):
            like_pattern = f'%{query}%'
            sql2 = """
                SELECT s.id, s.category, s.title, s.summary,
                       s.tags, s.access_count, s.last_accessed_at
                FROM scenarios s
                WHERE (s.title LIKE ? OR s.summary LIKE ?)
            """
            params2 = [like_pattern, like_pattern]
            if category:
                sql2 += " AND s.category = ?"
                params2.append(category)
            sql2 += " ORDER BY s.created_at DESC LIMIT ?"
            params2.append(max_results)

            cur = conn.execute(sql2, params2)
            for row in cur.fetchall():
                score = 1.0
                if time_decay:
                    score *= self._time_decay_factor(row['last_accessed_at'], 90)
                items.append({
                    'id': row['id'], 'type': 'scenario',
                    'category': row['category'], 'title': row['title'],
                    'summary': row['summary'], 'confidence': 0.5,
                    'importance': 0.5,
                    'tags': json.loads(row['tags']),
                    'score': round(score, 4)
                })
                chars += len(row['summary'])
                if chars >= budget:
                    break

        return items

    def _search_l1(self, conn, query: str, budget: int,
                   category: Optional[str], type_filter: Optional[str],
                   min_confidence: float, max_results: int,
                   time_decay: bool) -> List[Dict]:
        """Search L1 atoms using FTS5."""
        items = []
        chars = 0

        fts_query = self._escape_fts(query)
        sql = """
            SELECT a.id, a.type, a.category, a.subject, a.content,
                   a.confidence, a.importance, a.tags, a.access_count,
                   a.last_accessed_at,
                   rank AS score
            FROM atoms a
            JOIN atoms_fts fts ON fts.rowid = a.id
            WHERE atoms_fts MATCH ?
              AND a.confidence >= ?
        """
        params = [fts_query, min_confidence]

        if category:
            sql += " AND a.category = ?"
            params.append(category)
        if type_filter:
            sql += " AND a.type = ?"
            params.append(type_filter)

        sql += " ORDER BY rank LIMIT ?"
        params.append(max_results)

        try:
            cur = conn.execute(sql, params)
            for row in cur.fetchall():
                score = -row['score'] if row['score'] else 0
                if time_decay:
                    halflife = self.DECAY_HALFLIFE.get(row['type'], 90)
                    score *= self._time_decay_factor(row['last_accessed_at'], halflife)
                # Boost by importance
                score *= (0.5 + row['importance'])

                items.append({
                    'id': row['id'], 'type': row['type'],
                    'category': row['category'], 'subject': row['subject'],
                    'content': row['content'], 'confidence': row['confidence'],
                    'importance': row['importance'],
                    'tags': json.loads(row['tags']),
                    'score': round(score, 4)
                })
                chars += len(row['content'])
                if chars >= budget:
                    break
        except sqlite3.OperationalError:
            pass

        
        # LIKE fallback for CJK characters (unicode61 does not segment Chinese)
        if not items and self._has_cjk(query):
            like_pattern = f'%{query}%'
            sql2 = """
                SELECT a.id, a.type, a.category, a.subject, a.content,
                       a.confidence, a.importance, a.tags, a.access_count,
                       a.last_accessed_at
                FROM atoms a
                WHERE (a.subject LIKE ? OR a.content LIKE ?)
                  AND a.confidence >= ?
            """
            params2 = [like_pattern, like_pattern, min_confidence]
            if category:
                sql2 += " AND a.category = ?"
                params2.append(category)
            if type_filter:
                sql2 += " AND a.type = ?"
                params2.append(type_filter)
            sql2 += " ORDER BY a.importance DESC, a.created_at DESC LIMIT ?"
            params2.append(max_results)

            cur = conn.execute(sql2, params2)
            for row in cur.fetchall():
                score = 1.0 * (0.5 + row['importance'])
                if time_decay:
                    halflife = self.DECAY_HALFLIFE.get(row['type'], 90)
                    score *= self._time_decay_factor(row['last_accessed_at'], halflife)
                items.append({
                    'id': row['id'], 'type': row['type'],
                    'category': row['category'], 'subject': row['subject'],
                    'content': row['content'], 'confidence': row['confidence'],
                    'importance': row['importance'],
                    'tags': json.loads(row['tags']),
                    'score': round(score, 4)
                })
                chars += len(row['content'])
                if chars >= budget:
                    break

        return items

    def _has_cjk(self, text: str) -> bool:
        """Check if text contains CJK characters."""
        return bool(re.search(r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff]', text))

    def _escape_fts(self, query: str) -> str:
        """Escape query for FTS5. Split into tokens and join with AND."""
        # Remove special FTS5 characters
        cleaned = re.sub(r'[^\w\u4e00-\u9fff]+', ' ', query).strip()
        if not cleaned:
            return '*'
        tokens = cleaned.split()
        # Join with AND for more precise search
        return ' AND '.join(f'"{t}"' for t in tokens if len(t) > 0)

    def _time_decay_factor(self, last_accessed: Optional[str], halflife_days: float) -> float:
        """Calculate time decay factor (0.0-1.0). Recent = 1.0, older = lower."""
        if not last_accessed:
            return 0.5
        try:
            dt = datetime.fromisoformat(last_accessed)
            days_ago = (datetime.now() - dt).total_seconds() / 86400
            return 0.5 ** (days_ago / halflife_days)
        except (ValueError, TypeError):
            return 0.5

    # ================================================================
    # Memory Lifecycle
    # ================================================================

    def touch(self, atom_id: Optional[int] = None, scenario_id: Optional[int] = None):
        """Mark memory as accessed (updates access_count and last_accessed_at)."""
        conn = self._get_conn()
        try:
            if atom_id:
                conn.execute(
                    """UPDATE atoms SET access_count=access_count+1,
                       last_accessed_at=datetime('now','localtime')
                       WHERE id=?""",
                    (atom_id,)
                )
            if scenario_id:
                conn.execute(
                    """UPDATE scenarios SET access_count=access_count+1,
                       last_accessed_at=datetime('now','localtime')
                       WHERE id=?""",
                    (scenario_id,)
                )
            conn.commit()
        finally:
            conn.close()

    def decay(self, days_threshold: int = 90, min_importance: float = 0.3,
              dry_run: bool = False) -> List[int]:
        """
        Remove low-importance, long-unaccessed atoms (memory decay).

        Args:
            days_threshold: Days since last access to consider for decay
            min_importance: Only decay atoms below this importance
            dry_run: If True, return IDs that would be deleted without deleting

        Returns:
            List of deleted (or would-be-deleted) atom IDs
        """
        conn = self._get_conn()
        try:
            cur = conn.execute(
                """SELECT id FROM atoms
                   WHERE importance < ?
                     AND julianday('now','localtime') - julianday(last_accessed_at) > ?
                     AND type != 'preference'
                   ORDER BY last_accessed_at ASC""",
                (min_importance, days_threshold)
            )
            ids = [row['id'] for row in cur.fetchall()]

            if not dry_run and ids:
                placeholders = ','.join('?' * len(ids))
                conn.execute(f"DELETE FROM atoms WHERE id IN ({placeholders})", ids)
                conn.commit()

            return ids
        finally:
            conn.close()

    # ================================================================
    # Statistics & Maintenance
    # ================================================================

    def stats(self) -> Dict[str, Any]:
        """Get memory system statistics."""
        conn = self._get_conn()
        try:
            stats = {}
            for table in ['conversations', 'atoms', 'scenarios', 'persona']:
                cur = conn.execute(f"SELECT COUNT(*) as cnt FROM {table}")
                stats[f'{table}_count'] = cur.fetchone()['cnt']

            # Atom type breakdown
            cur = conn.execute(
                "SELECT type, COUNT(*) as cnt FROM atoms GROUP BY type"
            )
            stats['atoms_by_type'] = {row['type']: row['cnt'] for row in cur.fetchall()}

            # Category breakdown
            cur = conn.execute(
                "SELECT category, COUNT(*) as cnt FROM atoms GROUP BY category"
            )
            stats['atoms_by_category'] = {row['category']: row['cnt'] for row in cur.fetchall()}

            # DB size
            stats['db_size_bytes'] = os.path.getsize(self.db_path) if os.path.exists(self.db_path) else 0

            return stats
        finally:
            conn.close()

    def log_operation(self, operation: str, details: Optional[Dict] = None,
                      duration_ms: Optional[int] = None):
        """Log an operation for audit/debugging."""
        conn = self._get_conn()
        try:
            conn.execute(
                """INSERT INTO operations_log (operation, details, duration_ms)
                   VALUES (?, ?, ?)""",
                (operation, json.dumps(details or {}, ensure_ascii=False), duration_ms)
            )
            conn.commit()
        finally:
            conn.close()

    # ================================================================
    # Import from existing MEMORY.md
    # ================================================================

    def import_memory_md(self, md_path: str) -> Dict[str, int]:
        """
        Import existing MEMORY.md content as L1 atoms and L2 scenarios.
        Parses ## headings as scenario titles, content as atoms.

        Returns:
            Dict with 'atoms' and 'scenarios' counts
        """
        if not os.path.exists(md_path):
            return {'atoms': 0, 'scenarios': 0}

        with open(md_path, 'r', encoding='utf-8') as f:
            text = f.read()

        atoms_count = 0
        scenarios_count = 0
        current_section = None
        current_content = []

        for line in text.split('\n'):
            # Detect section headings
            if line.startswith('## '):
                # Save previous section as scenario
                if current_section and current_content:
                    content_text = '\n'.join(current_content).strip()
                    if len(content_text) > 20:
                        # Split long sections into atoms
                        chunks = self._split_into_atoms(content_text)
                        atom_ids = []
                        for chunk in chunks:
                            aid = self.add_atom(
                                type='semantic',
                                subject=chunk[:80],
                                content=chunk,
                                category='work',
                                source='import',
                                importance=0.7,
                                tags=[current_section.lower().replace(' ', '_')]
                            )
                            atom_ids.append(aid)
                            atoms_count += 1

                        self.add_scenario(
                            title=current_section,
                            summary=content_text[:200],
                            category='work',
                            atom_ids=atom_ids,
                            tags=[current_section.lower().replace(' ', '_')]
                        )
                        scenarios_count += 1

                current_section = line[3:].strip()
                current_content = []
            elif current_section:
                current_content.append(line)

        # Don't forget the last section
        if current_section and current_content:
            content_text = '\n'.join(current_content).strip()
            if len(content_text) > 20:
                chunks = self._split_into_atoms(content_text)
                atom_ids = []
                for chunk in chunks:
                    aid = self.add_atom(
                        type='semantic', subject=chunk[:80], content=chunk,
                        category='work', source='import', importance=0.7,
                        tags=[current_section.lower().replace(' ', '_')]
                    )
                    atom_ids.append(aid)
                    atoms_count += 1
                self.add_scenario(
                    title=current_section, summary=content_text[:200],
                    category='work', atom_ids=atom_ids,
                    tags=[current_section.lower().replace(' ', '_')]
                )
                scenarios_count += 1

        return {'atoms': atoms_count, 'scenarios': scenarios_count}

    def _split_into_atoms(self, text: str, max_chars: int = 500) -> List[str]:
        """Split text into atom-sized chunks at paragraph boundaries."""
        paragraphs = re.split(r'\n\n+', text)
        chunks = []
        current = ''

        for para in paragraphs:
            if len(current) + len(para) + 2 <= max_chars:
                current = (current + '\n\n' + para).strip() if current else para
            else:
                if current:
                    chunks.append(current)
                if len(para) <= max_chars:
                    current = para
                else:
                    # Force split long paragraphs at sentence boundaries
                    sentences = re.split(r'(?<=[。！？.!?])\s*', para)
                    current = ''
                    for sent in sentences:
                        if len(current) + len(sent) + 1 <= max_chars:
                            current = (current + ' ' + sent).strip() if current else sent
                        else:
                            if current:
                                chunks.append(current)
                            current = sent
        if current:
            chunks.append(current)

        return chunks

    # ================================================================
    # Export for MEMORY.md sync (L3 hot data)
    # ================================================================

    def export_persona_md(self) -> str:
        """Export L3 persona as Markdown for MEMORY.md header."""
        persona = self.get_all_persona()
        if not persona:
            return ''

        lines = ['### 用户画像（自动学习）', '']
        for key, value in persona.items():
            lines.append(f"- **{key}**: {value}")
        return '\n'.join(lines)

    def export_recent_atoms_md(self, days: int = 30, max_items: int = 20) -> str:
        """Export recent high-importance atoms as Markdown."""
        conn = self._get_conn()
        try:
            cur = conn.execute(
                """SELECT subject, content, type, category, importance
                   FROM atoms
                   WHERE importance >= 0.7
                     AND julianday('now','localtime') - julianday(created_at) <= ?
                   ORDER BY importance DESC, created_at DESC
                   LIMIT ?""",
                (days, max_items)
            )
            rows = cur.fetchall()
            if not rows:
                return ''

            lines = ['### 近期重要记忆', '']
            for row in rows:
                lines.append(f"- [{row['type'][:3].upper()}] {row['subject']}")
            return '\n'.join(lines)
        finally:
            conn.close()


# ================================================================
# CLI Interface
# ================================================================

def main():
    """CLI entry point for quick operations."""
    import argparse

    parser = argparse.ArgumentParser(description='OfficeAce Memory Plus')
    parser.add_argument('--db', required=True, help='Path to memory.db')
    sub = parser.add_subparsers(dest='command')

    # search
    sp = sub.add_parser('search', help='Search memory')
    sp.add_argument('query', help='Search query')
    sp.add_argument('--layers', nargs='+', default=['L3', 'L2', 'L1'])
    sp.add_argument('--category', default=None)
    sp.add_argument('--max-results', type=int, default=10)

    # stats
    sub.add_parser('stats', help='Show memory statistics')

    # decay
    dp = sub.add_parser('decay', help='Run memory decay')
    dp.add_argument('--days', type=int, default=90)
    dp.add_argument('--dry-run', action='store_true')

    # import-md
    ip = sub.add_parser('import-md', help='Import MEMORY.md')
    ip.add_argument('md_path', help='Path to MEMORY.md')

    # add-atom
    ap = sub.add_parser('add-atom', help='Add an atom manually')
    ap.add_argument('--type', required=True, choices=['episodic', 'instruction', 'semantic', 'preference'])
    ap.add_argument('--subject', required=True)
    ap.add_argument('--content', required=True)
    ap.add_argument('--category', default='general')
    ap.add_argument('--importance', type=float, default=0.5)

    args = parser.parse_args()
    mp = MemoryPlus(args.db)

    if args.command == 'search':
        result = mp.search(args.query, layers=args.layers,
                          category=args.category, max_results=args.max_results)
        print(json.dumps(result, ensure_ascii=False, indent=2))

    elif args.command == 'stats':
        print(json.dumps(mp.stats(), ensure_ascii=False, indent=2))

    elif args.command == 'decay':
        ids = mp.decay(days_threshold=args.days, dry_run=args.dry_run)
        action = "Would delete" if args.dry_run else "Deleted"
        print(f"{action} {len(ids)} atoms: {ids}")

    elif args.command == 'import-md':
        result = mp.import_memory_md(args.md_path)
        print(f"Imported {result['atoms']} atoms, {result['scenarios']} scenarios")

    elif args.command == 'add-atom':
        aid = mp.add_atom(type=args.type, subject=args.subject,
                         content=args.content, category=args.category,
                         importance=args.importance, source='manual')
        print(f"Added atom #{aid}")

    else:
        parser.print_help()


if __name__ == '__main__':
    main()
