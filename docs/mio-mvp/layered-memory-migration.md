# 分层记忆与人设系统迁移说明

## 目标

本次迁移把当前主线从“`SQLite + 规则回复` 的陪伴 MVP”升级为：

- `SQLite` 作为真相源和审计源
- `Chroma` 或内存向量层作为检索索引
- `MemoryRetriever` 负责跨层召回
- 小模型链路负责摘要、viewer 改写、preference / stance 提炼
- `PromptLoader + persona + style bank` 负责角色化输出
- `Speaker` 支持 LLM 路径和本地启发式兜底路径

保留不变的部分：

- `FastAPI` 接口层
- `SessionEventBus` SSE 事件协议
- `DialogueOrchestrator` 主编排骨架
- `relationship_state` / `mio_self_state` / `proactive_plan` 这套连续性状态

## 从旧版到当前版

### 旧版主线的问题

- 长期记忆只有 `episodic_memory` 和 `relationship_memory`
- `SpeakerService` 主要靠模板回复
- 没有独立的 persona / prompt / style bank 资产目录
- 没有向量检索层和索引重建能力

### 迁移后的关键新增

- SQL 新增：
  - `viewer_memory`
  - `user_preference`
  - `user_stance`
- 运行时新增：
  - `model_provider.py`
  - `vector_store.py`
  - `memory_runtime.py`
  - `memory_retriever.py`
  - `memory_formatter.py`
  - `prompt_loader.py`
  - `persona_loader.py`
  - `style_bank.py`
- 资产目录新增：
  - `apps/server/mio_server/assets/prompts/`
  - `apps/server/mio_server/assets/personas/mio/`

## 新记忆层定义

### `viewer_memory`

用于保存用户长期画像和生活习惯，当前通过 `category` 做逻辑分层：

- `formal_profile`
- `habit`
- `entertainment`
- `routine`
- `social`

### `user_preference`

保存用户明确表达的偏好、讨厌和回避项，核心字段：

- `topic`
- `polarity`
- `payload_json`

### `user_stance`

保存用户在重复话题上的稳定观点，核心字段：

- `topic`
- `payload_json.statement`

## 向量层说明

当前向量层集合：

- `summary`
- `episodic`
- `relationship`
- `viewer`
- `stance`
- `static_memory`
- `style_bank`

说明：

- SQL 仍是唯一可纠错、可删除、可审计的数据真相源。
- 向量层只做检索索引，不单独承载业务真相。
- 当删除、更正或索引损坏时，通过 `POST /v1/mio/memory/reindex` 全量重建。

## Speaker 与小模型路径

### Speaker

- 默认走本地启发式兜底，保证离线测试可跑。
- 配置 `MIO_USE_LIVE_MODELS=1` 且提供模型凭证后，可切到真实 LLM Speaker。
- `ACK` 继续规则化，`Final` 走 prompt 资产和记忆上下文。

### 小模型

当前接管的任务：

- 交互摘要
- 周期摘要
- viewer memory 改写
- preference 提炼
- stance 提炼

无可用小模型时退回启发式抽取，不阻塞主链路。

## 资产路径

- Prompt 根目录：`apps/server/mio_server/assets/prompts`
- Persona 根目录：`apps/server/mio_server/assets/personas`
- 当前默认 persona：`mio`

Mio 当前资产包括：

- `system_prompt.txt`
- `character_profile.json`
- `static_memories/core.json`
- `style_bank/meta.json`
- `style_bank/corpus.jsonl`

## 配置项

主要新增环境变量：

- `MIO_VECTOR_BACKEND`
- `MIO_CHROMA_PATH`
- `MIO_EMBEDDING_PROVIDER`
- `MIO_EMBEDDING_MODEL`
- `MIO_MEMORY_RETRIEVAL_MODE`
- `MIO_PROMPTS_PATH`
- `MIO_PERSONAS_PATH`
- `MIO_SPEAKER_PROVIDER`
- `MIO_SMALL_MODEL_PROVIDER`
- `MIO_USE_LIVE_MODELS`

## 测试覆盖

当前已覆盖：

- 分层记忆写入
- 类别过滤和 `profile -> viewer` 别名
- 记忆更正 / 删除审计
- 向量索引重建
- prompt 资产与 style bank 装配
- 搜索打断与 SSE 回放
