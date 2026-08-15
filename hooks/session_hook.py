# AI生成
#!/usr/bin/env python3
"""
OfficeAce Memory Plus - Session End Hook
========================================
Called after each conversation session to:
1. Capture conversation turns (L0)
2. Run distillation pipeline (L0→L1→L2→L3)
3. Sync hot data to MEMORY.md (L3)

This hook should be triggered by OfficeAce's session lifecycle.
It can also be run manually for periodic maintenance.

Usage:
  python session_hook.py --db path/to/memory.db --session-id SID
  python session_hook.py --db path/to/memory.db --daily-maintenance
"""

import sys
import json
import argparse
from pathlib import Path
from datetime import datetime

# Add both hooks/ and scripts/ directories to sys.path
for _p in [Path(__file__).parent, Path(__file__).parent.parent / 'scripts']:
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)

from memory_plus import MemoryPlus
from distill import run_full_pipeline, distill_l0_to_l1, distill_l1_to_l2, distill_l2_to_l3


def session_end(mp: MemoryPlus, session_id: str, memory_md_path: str = None) -> dict:
    """
    Process session end: distill and sync.

    Args:
        mp: MemoryPlus instance
        session_id: The session that just ended
        memory_md_path: Optional path to MEMORY.md for L3 sync

    Returns:
        Result dict with distillation counts
    """
    result = run_full_pipeline(mp, session_id)

    # Sync persona to MEMORY.md if path provided
    if memory_md_path:
        sync_memory_md(mp, memory_md_path)

    return result


def sync_memory_md(mp: MemoryPlus, md_path: str):
    """
    Sync L3 persona and recent atoms to MEMORY.md header.
    Preserves existing content, only updates the auto-generated section.
    """
    import os
    if not os.path.exists(md_path):
        return

    with open(md_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Generate auto-section
    persona_md = mp.export_persona_md()
    recent_md = mp.export_recent_atoms_md()
    auto_section = f"\n<!-- OAMP-AUTO-START -->\n{persona_md}\n\n{recent_md}\n<!-- OAMP-AUTO-END -->\n"

    # Replace existing auto-section or append
    import re
    if '<!-- OAMP-AUTO-START -->' in content:
        content = re.sub(
            r'<!-- OAMP-AUTO-START -->.*?<!-- OAMP-AUTO-END -->',
            auto_section.strip(),
            content,
            flags=re.DOTALL
        )
    else:
        content += auto_section

    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(content)


def daily_maintenance(mp: MemoryPlus) -> dict:
    """
    Run daily maintenance tasks:
    1. Full distillation pipeline
    2. Memory decay (remove stale atoms)
    3. Statistics report
    """
    result = {}

    # Full distillation
    result['distill'] = run_full_pipeline(mp)

    # Memory decay
    decayed = mp.decay(days_threshold=90, min_importance=0.3)
    result['decayed'] = len(decayed)

    # Stats
    result['stats'] = mp.stats()

    return result


def main():
    parser = argparse.ArgumentParser(description='OAMP Session Hook')
    parser.add_argument('--db', required=True, help='Path to memory.db')
    parser.add_argument('--session-id', default=None, help='Session ID')
    parser.add_argument('--memory-md', default=None, help='Path to MEMORY.md for sync')
    parser.add_argument('--daily-maintenance', action='store_true',
                       help='Run daily maintenance instead of session hook')

    args = parser.parse_args()
    mp = MemoryPlus(args.db)

    if args.daily_maintenance:
        result = daily_maintenance(mp)
        print(f"日常维护完成:")
        print(f"  蒸馏: L1={result['distill']['l1_atoms']}, "
              f"L2={result['distill']['l2_scenarios']}, "
              f"L3={result['distill']['l3_traits']}")
        print(f"  衰减: 清理 {result['decayed']} 条过期记忆")
        print(f"  统计: {json.dumps(result['stats'], ensure_ascii=False)}")
    elif args.session_id:
        result = session_end(mp, args.session_id, args.memory_md)
        print(f"会话结束处理: L1={result['l1_atoms']}, "
              f"L2={result['l2_scenarios']}, L3={result['l3_traits']}")
    else:
        print("请指定 --session-id 或 --daily-maintenance")


if __name__ == '__main__':
    main()
