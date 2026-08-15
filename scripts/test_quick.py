# AI生成
#!/usr/bin/env python3
"""Quick test for OAMP core engine."""
import sys, os, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory_plus import MemoryPlus

db = os.path.join(tempfile.gettempdir(), 'oamp_test.db')
if os.path.exists(db):
    os.remove(db)

mp = MemoryPlus(db)
print('1. DB initialized OK')

# L0
cid = mp.capture_conversation('test', 'user', 'I prefer concise writing style', token_count=8)
print(f'2. L0 capture: conv_id={cid}')

# L1
aid = mp.add_atom(type='preference', subject='writing style', content='User prefers concise writing', importance=0.8)
print(f'3. L1 add: atom_id={aid}')

# L2
sid = mp.add_scenario(title='Writing preferences', summary='User prefers concise style, no wordy language', atom_ids=[aid])
print(f'4. L2 add: scenario_id={sid}')

# L3
mp.set_persona('writing_style', 'concise')
val = mp.get_persona('writing_style')
print(f'5. L3 persona: writing_style={val}')

# Search
r = mp.search('writing')
print(f'6. Search "writing": {len(r["results"])} layers with results')
for layer_r in r['results']:
    print(f'   Layer {layer_r["layer"]}: {len(layer_r["items"])} items')

# Stats
s = mp.stats()
print(f'7. Stats: L0={s["conversations_count"]} L1={s["atoms_count"]} L2={s["scenarios_count"]} L3={s["persona_count"]}')

# Decay
decayed = mp.decay(dry_run=True)
print(f'8. Decay dry-run: {len(decayed)} atoms would be removed')

# Cleanup
os.remove(db)
print('\nALL TESTS PASSED!')
