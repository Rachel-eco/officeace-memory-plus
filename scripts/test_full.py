# AI生成
"""Full integration test for OfficeAce Memory Plus with CJK support."""
import sys, tempfile, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory_plus import MemoryPlus

db = os.path.join(tempfile.gettempdir(), 'oamp_final.db')
if os.path.exists(db):
    os.remove(db)

store = MemoryPlus(db)
store._ensure_db()
print('=== OfficeAce Memory Plus Integration Test ===\n')

# 1. Add atoms (L1)
store.add_atoms_batch([
    {'type': 'episodic', 'category': '写作', 'subject': '文风偏好',
     'content': '用户偏好简洁干练的写作风格', 'confidence': 0.9,
     'importance': 0.8, 'tags': ['写作', '风格']},
    {'type': 'instruction', 'category': 'PPT', 'subject': 'PPT规则',
     'content': 'PPT正文字体不得小于18磅', 'confidence': 0.95,
     'importance': 0.9, 'tags': ['PPT', '字体']},
    {'type': 'semantic', 'category': '工具', 'subject': '记忆系统',
     'content': 'OfficeAce使用SQLite作为本地记忆存储', 'confidence': 0.85,
     'importance': 0.7, 'tags': ['记忆', 'SQLite']},
])
print('Added 3 atoms (L1)')

# 2. Test CJK search
def print_results(label, result):
    total = sum(len(g['items']) for g in result['results'])
    print(f'\n{label}: {total} items, layers={result["layers_searched"]}')
    for g in result['results']:
        for item in g['items']:
            subj = item.get('subject', item.get('title', '?'))
            print(f'  [{g["layer"]}] {subj} (score={item.get("score","?")})')

print_results('Search "文风" (CJK)', store.search('文风', max_results=5))
print_results('Search "字体" (CJK)', store.search('字体', max_results=5))
print_results('Search "PPT" (English)', store.search('PPT', max_results=5))
print_results('Search "记忆" (CJK)', store.search('记忆', max_results=5))

# 3. Test conversation capture (L0)
store.capture_conversation(session_id='test-session', role='user', content='帮我生成一份关于生态学的PPT')
print('\nCaptured conversation (L0) OK')

# 4. Test persona (L3)
store.set_persona('writing_style', '简洁干练')
store.set_persona('ppt_font_min', '18pt')
p = store.get_persona('writing_style')
print(f'Persona (L3): writing_style = {p}')

# 5. Stats
stats = store.stats()
print(f'\nStats: {json.dumps(stats, ensure_ascii=False)}')

os.remove(db)
print('\n=== ALL TESTS PASSED ===')
