# OfficeAce Memory Plus

## 概述

OfficeAce Memory Plus (OAMP) 是参照 TencentDB Agent Memory 四层架构设计的本地增强记忆系统，专为 OfficeAce 平台优化。

**核心价值**：解决 OfficeAce "健忘症"——自动捕获对话、蒸馏提取关键事实、结构化检索（含中文搜索回退）。

## 系统要求

| 项目 | 要求 |
|------|------|
| Python | >= 3.10 |
| SQLite | >= 3.35 (FTS5 支持) |
| 外部依赖 | 无（纯标准库） |

## 安装

### 方式一：作为 OfficeAce 技能安装

将本项目目录复制到 OfficeAce 技能目录：

```bash
# Windows
xcopy /E /I officeace-memory-plus %APPDATA%\.officeclaw\skills\officeace-memory-plus

# macOS/Linux
cp -r officeace-memory-plus ~/.officeclaw/skills/officeace-memory-plus
```

### 方式二：独立使用

```bash
git clone https://github.com/yourname/officeace-memory-plus.git
cd officeace-memory-plus
python scripts/setup.py
```

## 使用步骤

### Step 1: 初始化记忆库

```python
from scripts.memory_plus import MemoryPlus

store = MemoryPlus(db_path='~/.officeclaw/memory-tdai/memory_plus.db')
store._ensure_db()
```

### Step 2: 捕获对话 (L0)

每次会话结束时自动调用：

```python
store.capture_conversation(
    session_id='session-001',
    role='user',
    content='用户消息内容'
)
```

### Step 3: 蒸馏提取 (L0→L1→L2→L3)

```python
from scripts.distill import DistillPipeline

pipeline = DistillPipeline(store)
pipeline.conversations_to_atoms(session_id='session-001')  # L0→L1
pipeline.atoms_to_scenarios()                               # L1→L2
pipeline.scenarios_to_persona()                             # L2→L3
```

### Step 4: 检索记忆

```python
# 自动分层检索：L3→L2→L1，CJK 自动回退
results = store.search('文风偏好', max_results=10)

# 结果结构
# {
#   'results': [
#     {'layer': 'L1', 'type': 'atoms', 'items': [...]},
#     {'layer': 'L3', 'type': 'persona', 'items': [...]}
#   ],
#   'total_chars': 256,
#   'layers_searched': ['L3', 'L2', 'L1'],
#   'query': '文风偏好'
# }
```

### Step 5: 管理用户画像 (L3)

```python
store.set_persona('writing_style', '简洁干练')
store.set_persona('ppt_font_min', '18pt')
style = store.get_persona('writing_style')  # → '简洁干练'
```

## 自动化：会话钩子

配置 OfficeAce 在每次会话结束时自动捕获并蒸馏：

```python
from hooks.session_hook import SessionHook

hook = SessionHook(store)
hook.on_session_end(session_id='session-001', messages=message_list)
```

## 架构说明

### 四层记忆

| 层级 | 名称 | 功能 | 检索 |
|------|------|------|------|
| L0 | 原始对话 | 自动捕获所有对话 | 时间范围 |
| L1 | 原子事实 | 提取关键信息 (episodic/instruction/semantic) | FTS5 + CJK LIKE |
| L2 | 场景经验 | 按场景聚类归并 | FTS5 + CJK LIKE |
| L3 | 用户画像 | 长期偏好与行为模式 | KV 精确 |

### CJK 搜索回退

FTS5 默认使用 unicode61 tokenizer，不支持中文分词。OAMP 自动检测查询中的 CJK 字符，降级为 LIKE 模糊匹配：

```
FTS5 BM25 搜索 → 0 结果 → 检测到 CJK → LIKE '%查询词%' 搜索 → 返回结果
```

### 时间衰减评分

越近期的记忆权重越高，按指数衰减：

```
score = base_score × 2^(-elapsed_days / halflife)
```

| 记忆类型 | 半衰期 |
|----------|--------|
| episodic | 90天 |
| instruction | 180天 |
| semantic | 365天 |

## 迁移现有数据

```bash
python scripts/setup.py --migrate-memory-md ~/.officeclaw/memory/MEMORY.md
```

## 测试

```bash
# 快速冒烟测试
python scripts/test_quick.py

# 蒸馏流水线测试
python scripts/test_distill.py

# 完整集成测试（含 CJK 搜索）
python scripts/test_full.py
```

## 配置

在 `openclaw.json` 或 OfficeAce 配置中添加：

```json
{
  "memory_plus": {
    "db_path": "~/.officeclaw/memory-tdai/memory_plus.db",
    "distill_every_n_sessions": 3,
    "l1_idle_timeout_seconds": 10,
    "search_budget_chars": 4000,
    "decay_halflife": {
      "episodic": 90,
      "instruction": 180,
      "semantic": 365
    }
  }
}
```

## 常见问题

### Q: 中文搜索返回空结果？

OAMP 已内置 CJK LIKE 回退，正常情况下中文搜索应返回结果。如果仍为空，请确认：
1. 数据已写入（`store.stats()` 检查）
2. 搜索词与存储内容有子串匹配

### Q: 蒸馏不触发？

检查 `distill_every_n_sessions` 配置（默认 3），需要积累足够对话才触发。

### Q: 如何备份记忆数据？

直接复制 SQLite 数据库文件即可：
```bash
cp ~/.officeclaw/memory-tdai/memory_plus.db backup/
```

## 许可证

MIT License
