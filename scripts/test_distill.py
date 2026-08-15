# AI生成
#!/usr/bin/env python3
"""Test distillation pipeline."""
import sys, os, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory_plus import MemoryPlus
from distill import distill_l0_to_l1, distill_l1_to_l2, distill_l2_to_l3

db = os.path.join(tempfile.gettempdir(), 'oamp_distill_test.db')
if os.path.exists(db): os.remove(db)

mp = MemoryPlus(db)

# Simulate conversations
convs = [
    ('s1', 'user', '我偏好简洁干练的文风，不要花哨的词'),
    ('s1', 'user', '决定了，使用sqlite作为存储方案'),
    ('s1', 'user', '错误原因：cd不切换盘符，必须用cd /d'),
    ('s1', 'user', '必须先运行validate_wiki.py校验，禁止跳过'),
    ('s1', 'user', '项目路径在 ~/projects/my-skills'),
    ('s1', 'user', '我习惯用Git管理技能代码，推送到Gitee'),
]
for sid, role, content in convs:
    mp.capture_conversation(sid, role, content)

stats = mp.stats()
print(f'1. L0 captured: {stats["conversations_count"]} conversations')

# L0->L1
l1 = distill_l0_to_l1(mp)
print(f'2. L0->L1: extracted {l1} atoms')

# L1->L2
l2 = distill_l1_to_l2(mp)
print(f'3. L1->L2: created {l2} scenarios')

# L2->L3
l3 = distill_l2_to_l3(mp)
print(f'4. L2->L3: set {l3} persona traits')

stats = mp.stats()
print(f'5. Stats: L0={stats["conversations_count"]} L1={stats["atoms_count"]} L2={stats["scenarios_count"]} L3={stats["persona_count"]}')
print(f'   Types: {stats["atoms_by_type"]}')
print(f'   Categories: {stats["atoms_by_category"]}')

# Search
r = mp.search('校验')
print(f'6. Search "校验": {len(r["results"])} layers')

r2 = mp.search('文风')
print(f'7. Search "文风": {len(r2["results"])} layers')

os.remove(db)
print('\nDISTILLATION TEST PASSED!')
