# AI生成
#!/usr/bin/env python3
"""
OfficeAce Memory Plus - Setup Script
====================================
Initializes the memory database, imports existing MEMORY.md,
and configures hooks for automatic distillation.

Usage:
  python setup.py --memory-dir "path/to/memory/directory"
"""

import os
import sys
import json
import shutil
import argparse
from pathlib import Path

sys_path = str(Path(__file__).parent)
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from memory_plus import MemoryPlus


def setup(memory_dir: str, import_existing: bool = True) -> dict:
    """
    Set up OfficeAce Memory Plus in the given memory directory.

    Args:
        memory_dir: Path to OfficeAce's memory directory
        import_existing: Whether to import existing MEMORY.md

    Returns:
        Setup result dict
    """
    memory_dir = Path(memory_dir)
    result = {
        'db_path': str(memory_dir / 'memory.db'),
        'initialized': False,
        'imported': None,
        'stats': None,
    }

    # 1. Initialize database
    print(f"[1/4] 初始化数据库: {result['db_path']}")
    mp = MemoryPlus(result['db_path'])
    result['initialized'] = True

    # 2. Import existing MEMORY.md
    memory_md = memory_dir / 'MEMORY.md'
    if import_existing and memory_md.exists():
        print(f"[2/4] 导入现有 MEMORY.md ({memory_md.stat().st_size / 1024:.1f} KB)...")
        import_result = mp.import_memory_md(str(memory_md))
        result['imported'] = import_result
        print(f"      导入 {import_result['atoms']} 个原子事实, "
              f"{import_result['scenarios']} 个场景经验")
    else:
        print("[2/4] 跳过 MEMORY.md 导入")

    # 3. Import USER.md as persona traits
    user_md = memory_dir / 'workspace_config' / 'agent_office' / 'USER.md'
    if user_md.exists():
        print(f"[3/4] 导入 USER.md 作为 L3 用户画像...")
        with open(user_md, 'r', encoding='utf-8') as f:
            content = f.read()
        # Parse ## headings as persona keys
        import re
        sections = re.findall(r'##\s+(.+?)\n(.+?)(?=\n##|\Z)', content, re.DOTALL)
        for title, body in sections:
            key = f"user_{title.lower().replace(' ', '_').replace('：', '')}"
            value = body.strip()[:500]
            mp.set_persona(key, value, source='explicit', confidence=0.95)
        print(f"      导入 {len(sections)} 个画像特征")
    else:
        print("[3/4] 跳过 USER.md 导入")

    # 4. Show stats
    result['stats'] = mp.stats()
    print(f"[4/4] 记忆系统统计:")
    print(f"      对话(L0): {result['stats']['conversations_count']}")
    print(f"      原子(L1): {result['stats']['atoms_count']}")
    print(f"      场景(L2): {result['stats']['scenarios_count']}")
    print(f"      画像(L3): {result['stats']['persona_count']}")
    print(f"      数据库大小: {result['stats']['db_size_bytes'] / 1024:.1f} KB")

    return result


def main():
    parser = argparse.ArgumentParser(description='OfficeAce Memory Plus Setup')
    parser.add_argument(
        '--memory-dir',
        default=os.environ.get(
            'OAMP_MEMORY_DIR',
            str(Path.home() / '.office-claw' / '.jiuwenclaw' / 'service_default'
                / 'agent_office' / 'agent' / 'jiuwenclaw_workspace' / 'memory')
        ),
        help='Path to OfficeAce memory directory (env: OAMP_MEMORY_DIR)'
    )
    parser.add_argument('--no-import', action='store_true',
                       help='Skip importing existing MEMORY.md')

    args = parser.parse_args()
    result = setup(args.memory_dir, import_existing=not args.no_import)
    print(f"\n✅ 安装完成! 数据库: {result['db_path']}")


if __name__ == '__main__':
    main()
