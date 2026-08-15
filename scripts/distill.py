# AI生成
#!/usr/bin/env python3
"""
OfficeAce Memory Plus - Distillation Pipeline
==============================================
Automatically extracts atomic facts from conversations (L0→L1),
clusters atoms into scenarios (L1→L2), and updates persona (L2→L3).

This script is designed to be called by OfficeAce's hook system
after each conversation session ends, or periodically via cron.

Usage:
  python distill.py --db path/to/memory.db [--session-id SID] [--full]
"""

import sqlite3
import json
import re
import time
import os
import argparse
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional, Any

# Add parent to path for imports
sys_path = str(Path(__file__).parent)
if sys_path not in __import__('sys').path:
    __import__('sys').path.insert(0, sys_path)

from memory_plus import MemoryPlus


# ================================================================
# L0 → L1: Conversation to Atom Extraction
# ================================================================

# Pattern-based extractors (no LLM needed for common patterns)
EXTRACTION_PATTERNS = [
    # User preferences
    {
        'pattern': r'(?:我喜欢|我偏好|我习惯|我通常|我一般|我总是|我从不|我不要|我不喜欢|我希望|我要求)(.+)',
        'type': 'preference',
        'category': 'preference',
        'importance': 0.8,
    },
    # Decisions
    {
        'pattern': r'(?:决定|确定|选择|采用|使用)(?:了|用)?(.+?)(?:方案|方式|方法|工具|技术|配置)',
        'type': 'episodic',
        'category': 'decision',
        'importance': 0.7,
    },
    # Error fixes / lessons
    {
        'pattern': r'(?:错误|问题|bug|失败|报错|原因|根因|教训)(?:是|：|:)(.+)',
        'type': 'instruction',
        'category': 'error_fix',
        'importance': 0.8,
    },
    # Rules / constraints
    {
        'pattern': r'(?:必须|禁止|不允许|不能|规则|约束|要求)(.+)',
        'type': 'instruction',
        'category': 'work',
        'importance': 0.9,
    },
    # Project info
    {
        'pattern': r'(?:项目|工程|仓库|目录|文件|路径)(?:是|在|：|:)(.+)',
        'type': 'semantic',
        'category': 'project',
        'importance': 0.6,
    },
    # Skill/config info
    {
        'pattern': r'(?:技能|插件|配置|安装|部署)(.+)',
        'type': 'semantic',
        'category': 'skill',
        'importance': 0.6,
    },
]


def extract_atoms_from_conversation(
    mp: MemoryPlus,
    session_id: Optional[str] = None,
    conv_ids: Optional[List[int]] = None,
    min_content_length: int = 20
) -> List[Dict]:
    """
    Extract L1 atoms from L0 conversations using pattern matching.

    This is the pattern-based extractor that works without LLM.
    For LLM-based extraction, see the hook template.

    Args:
        mp: MemoryPlus instance
        session_id: Optional session filter
        conv_ids: Optional specific conversation IDs
        min_content_length: Minimum content length to process

    Returns:
        List of extracted atom dicts
    """
    conn = mp._get_conn()
    extracted = []

    try:
        # Get unprocessed conversations
        sql = """
            SELECT c.id, c.session_id, c.role, c.content, c.timestamp
            FROM conversations c
            LEFT JOIN atoms a ON a.source_conv_id = c.id
            WHERE a.id IS NULL
              AND c.role = 'user'
              AND LENGTH(c.content) >= ?
        """
        params = [min_content_length]

        if session_id:
            sql += " AND c.session_id = ?"
            params.append(session_id)
        if conv_ids:
            placeholders = ','.join('?' * len(conv_ids))
            sql += f" AND c.id IN ({placeholders})"
            params.extend(conv_ids)

        sql += " ORDER BY c.timestamp DESC LIMIT 100"

        cur = conn.execute(sql, params)
        conversations = cur.fetchall()

        for conv in conversations:
            content = conv['content']

            # Try each extraction pattern
            for extractor in EXTRACTION_PATTERNS:
                matches = re.findall(extractor['pattern'], content, re.IGNORECASE)
                for match in matches:
                    match_text = match.strip()
                    if len(match_text) < 5:
                        continue

                    # Deduplicate: check if similar atom already exists
                    existing = conn.execute(
                        "SELECT id FROM atoms WHERE subject LIKE ? LIMIT 1",
                        (f'%{match_text[:30]}%',)
                    ).fetchone()

                    if not existing:
                        atom = {
                            'source_conv_id': conv['id'],
                            'type': extractor['type'],
                            'category': extractor['category'],
                            'subject': match_text[:80],
                            'content': match_text[:500],
                            'confidence': 0.7,  # Pattern-based = moderate confidence
                            'importance': extractor['importance'],
                            'source': 'distillation',
                            'tags': [extractor['category']],
                        }
                        extracted.append(atom)

        # Also extract key-value pairs from structured content
        for conv in conversations:
            content = conv['content']
            # Match patterns like "key: value" or "key = value" or "key是value"
            kv_matches = re.findall(
                r'(?:^|\n)\s*[-*]?\s*(\S+(?:\s\S+){0,3})\s*[:：=是]\s*(.+?)(?:\n|$)',
                content
            )
            for key, value in kv_matches:
                key = key.strip()
                value = value.strip()
                if len(key) < 2 or len(value) < 3:
                    continue
                # Skip common non-factual patterns
                if key.lower() in ('example', '示例', 'eg', 'e.g.'):
                    continue

                existing = conn.execute(
                    "SELECT id FROM atoms WHERE subject LIKE ? LIMIT 1",
                    (f'%{key}%',)
                ).fetchone()

                if not existing:
                    atom = {
                        'source_conv_id': conv['id'],
                        'type': 'semantic',
                        'category': 'work',
                        'subject': f"{key}: {value}"[:80],
                        'content': f"{key}: {value}"[:500],
                        'confidence': 0.6,
                        'importance': 0.5,
                        'source': 'distillation',
                        'tags': ['key_value'],
                    }
                    extracted.append(atom)

    finally:
        conn.close()

    return extracted


def distill_l0_to_l1(mp: MemoryPlus, session_id: Optional[str] = None) -> int:
    """
    Run L0→L1 distillation pipeline.

    Returns:
        Number of atoms created
    """
    start = time.time()
    extracted = extract_atoms_from_conversation(mp, session_id)

    if extracted:
        ids = mp.add_atoms_batch(extracted)
        mp.log_operation('distill_l1', {
            'atoms_created': len(ids),
            'session_id': session_id
        }, int((time.time() - start) * 1000))
        return len(ids)
    return 0


# ================================================================
# L1 → L2: Atom Clustering into Scenarios
# ================================================================

def distill_l1_to_l2(mp: MemoryPlus, min_cluster_size: int = 3) -> int:
    """
    Cluster related L1 atoms into L2 scenarios.

    Uses category + tag-based clustering (simple but effective).
    For semantic clustering, an LLM-based version would be needed.

    Returns:
        Number of scenarios created/updated
    """
    conn = mp._get_conn()
    scenarios_created = 0
    start = time.time()

    try:
        # Find atoms not yet in any scenario
        cur = conn.execute("""
            SELECT a.id, a.type, a.category, a.subject, a.content, a.tags
            FROM atoms a
            WHERE a.id NOT IN (
                SELECT DISTINCT json_each.value
                FROM scenarios, json_each(scenarios.atom_ids)
            )
            AND a.importance >= 0.5
            ORDER BY a.category, a.created_at DESC
        """)
        orphan_atoms = cur.fetchall()

        if len(orphan_atoms) < min_cluster_size:
            return 0

        # Group by category
        by_category: Dict[str, List] = {}
        for atom in orphan_atoms:
            cat = atom['category']
            if cat not in by_category:
                by_category[cat] = []
            by_category[cat].append(dict(atom))

        # Create scenarios for categories with enough atoms
        for category, atoms in by_category.items():
            if len(atoms) < min_cluster_size:
                continue

            # Skip if scenario for this category already exists
            existing = conn.execute(
                "SELECT id FROM scenarios WHERE category=? AND title LIKE ?",
                (category, f'%{category}%')
            ).fetchone()

            if existing:
                continue

            atom_ids = [a['id'] for a in atoms[:20]]  # Cap at 20 atoms per scenario
            subjects = [a['subject'] for a in atoms[:10]]
            summary = '; '.join(subjects[:5])

            # Extract common tags
            all_tags = set()
            for a in atoms:
                try:
                    tags = json.loads(a['tags'])
                    all_tags.update(tags)
                except (json.JSONDecodeError, TypeError):
                    pass

            mp.add_scenario(
                title=f"{category} 经验汇总",
                summary=summary,
                category=category,
                atom_ids=atom_ids,
                tags=list(all_tags)[:10]
            )
            scenarios_created += 1

    finally:
        conn.close()

    if scenarios_created > 0:
        mp.log_operation('distill_l2', {
            'scenarios_created': scenarios_created
        }, int((time.time() - start) * 1000))

    return scenarios_created


# ================================================================
# L2 → L3: Persona Learning
# ================================================================

# Persona extraction rules
PERSONA_RULES = [
    # Writing preferences
    {
        'key': 'writing_style',
        'pattern': r'(?:写作|文风|风格|语气|措辞)(?:偏好|习惯|要求|风格)',
        'category': 'preference',
    },
    # Work style
    {
        'key': 'work_style',
        'pattern': r'(?:工作|协作|流程|效率)(?:方式|风格|习惯)',
        'category': 'preference',
    },
    # Tool preferences
    {
        'key': 'tool_preferences',
        'pattern': r'(?:工具|软件|编辑器|IDE)(?:偏好|选择|习惯)',
        'category': 'preference',
    },
]


def distill_l2_to_l3(mp: MemoryPlus) -> int:
    """
    Learn persona traits from L2 scenarios and L1 preference atoms.

    Returns:
        Number of persona traits set
    """
    conn = mp._get_conn()
    traits_set = 0
    start = time.time()

    try:
        # Extract from preference-type atoms
        cur = conn.execute("""
            SELECT subject, content, COUNT(*) as freq
            FROM atoms
            WHERE type = 'preference'
            GROUP BY subject
            HAVING freq >= 1
            ORDER BY freq DESC
        """)

        for row in cur.fetchall():
            key = f"pref_{row['subject'][:30].lower().replace(' ', '_')}"
            value = row['content'][:200]
            mp.set_persona(key, value, source='accumulated', confidence=0.7)
            traits_set += 1

        # Extract from instruction-type atoms (user rules)
        cur = conn.execute("""
            SELECT subject, content
            FROM atoms
            WHERE type = 'instruction'
              AND importance >= 0.8
            ORDER BY importance DESC
            LIMIT 10
        """)

        instructions = [f"- {row['subject']}" for row in cur.fetchall()]
        if instructions:
            mp.set_persona('user_rules', '\n'.join(instructions),
                          source='accumulated', confidence=0.9)
            traits_set += 1

    finally:
        conn.close()

    if traits_set > 0:
        mp.log_operation('distill_l3', {
            'traits_set': traits_set
        }, int((time.time() - start) * 1000))

    return traits_set


# ================================================================
# Full Pipeline
# ================================================================

def run_full_pipeline(mp: MemoryPlus, session_id: Optional[str] = None) -> Dict[str, int]:
    """
    Run the complete distillation pipeline: L0→L1→L2→L3.

    Returns:
        Dict with counts for each stage
    """
    result = {}

    # Stage 1: L0 → L1
    result['l1_atoms'] = distill_l0_to_l1(mp, session_id)

    # Stage 2: L1 → L2 (only if we got new atoms)
    if result['l1_atoms'] > 0:
        result['l2_scenarios'] = distill_l1_to_l2(mp)
    else:
        result['l2_scenarios'] = 0

    # Stage 3: L2 → L3 (always try, as persona may need updates)
    result['l3_traits'] = distill_l2_to_l3(mp)

    return result


# ================================================================
# CLI
# ================================================================

def main():
    parser = argparse.ArgumentParser(description='OAMP Distillation Pipeline')
    parser.add_argument('--db', required=True, help='Path to memory.db')
    parser.add_argument('--session-id', default=None, help='Filter by session ID')
    parser.add_argument('--stage', choices=['l1', 'l2', 'l3', 'full'], default='full',
                       help='Which distillation stage to run')
    parser.add_argument('--dry-run', action='store_true', help='Preview without writing')

    args = parser.parse_args()
    mp = MemoryPlus(args.db)

    if args.stage == 'l1':
        count = distill_l0_to_l1(mp, args.session_id)
        print(f"L0→L1: Extracted {count} atoms")
    elif args.stage == 'l2':
        count = distill_l1_to_l2(mp)
        print(f"L1→L2: Created {count} scenarios")
    elif args.stage == 'l3':
        count = distill_l2_to_l3(mp)
        print(f"L2→L3: Set {count} persona traits")
    elif args.stage == 'full':
        result = run_full_pipeline(mp, args.session_id)
        print(f"Full pipeline: L1={result['l1_atoms']} atoms, "
              f"L2={result['l2_scenarios']} scenarios, "
              f"L3={result['l3_traits']} traits")


if __name__ == '__main__':
    main()
