# Mio MVP 数据模型与治理

## 1. 文档目标

本文档定义 Mio MVP 的核心数据模型、记忆分层、关系状态、自身状态、敏感信息治理和审计链路。目标不是“把所有聊天都存起来”，而是让系统能准确记住、稳定纠错、可控删除，并把关系资产做成可演进的结构。

## 2. 设计原则

- 原始聊天、会话摘要和长期记忆必须严格分层。
- 默认少记，先保证准确和有用，再扩大写入范围。
- 用户必须对长期影响拥有纠错、删除和禁止写入的控制权。
- 高敏感信息不默认进入向量检索，不默认外发到第三方模型。
- 所有重要数据动作都必须带审计记录。

### 当前实现快照

- 当前服务端已经落地为 `SQLite 真相源 + Chroma / 内存向量索引 + SSE 事件总线`。
- SQL 已实现的长期记忆类型包括：
  - `episodic_memory`
  - `relationship_memory`
  - `viewer_memory`
  - `user_preference`
  - `user_stance`
- `viewer_memory.category` 当前用于管理：
  - `formal_profile`
  - `habit`
  - `entertainment`
  - `routine`
  - `social`
- 向量层当前集合包括：
  - `summary`
  - `episodic`
  - `relationship`
  - `viewer`
  - `stance`
  - `static_memory`
  - `style_bank`
- 真实 LLM 不可用时，Speaker 和小模型链路会回退到启发式兜底，以保证本地测试和离线运行稳定。

## 3. 存储分层

| 层级 | 作用 | 典型保存期 | 是否进入长期检索 |
| --- | --- | --- | --- |
| Raw Conversation | 原始消息与事件回放 | 按合规策略保存 | 否 |
| Session Summary | 会话摘要与短中期上下文压缩 | 天到周级 | 是，限当前会话或近期会话 |
| Long-term Memory | 用户事实、偏好、事件、关系线索 | 长期 | 是 |
| Sensitive Vault | 高敏感信息原文密文 | 长期但强管控 | 否，默认只用脱敏摘要参与判断 |
| Audit Log | 变更追踪、导出删除记录 | 长期 | 否 |

当前 MVP 物理实现：

- 事务型主库：`SQLite`
- 会话事件流：进程内 `SessionEventBus`
- 向量检索：`Chroma`，测试环境可退化为内存向量层
- 审计：`memory_audit_log`

## 4. 核心实体关系

```mermaid
erDiagram
    USER_PROFILE ||--o{ USER_PREFERENCE : has
    USER_PROFILE ||--o{ VIEWER_MEMORY : has
    USER_PROFILE ||--o{ USER_STANCE : has
    USER_PROFILE ||--o{ CONVERSATION_SESSION : owns
    CONVERSATION_SESSION ||--o{ CONVERSATION_TURN : contains
    CONVERSATION_SESSION ||--o{ SESSION_SUMMARY : snapshots
    USER_PROFILE ||--o{ EPISODIC_MEMORY : owns
    USER_PROFILE ||--o{ RELATIONSHIP_MEMORY : owns
    USER_PROFILE ||--|| RELATIONSHIP_STATE : has
    USER_PROFILE ||--|| MIO_SELF_STATE : has
    USER_PROFILE ||--o{ SENSITIVE_VAULT : protects
    USER_PROFILE ||--o{ PROACTIVE_PLAN : schedules
    USER_PROFILE ||--o{ MEMORY_AUDIT_LOG : tracks
```

## 5. 核心表结构

### 5.1 `user_profile`

用途：稳定基础画像，承载最小身份和语言时区信息。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `user_id` | string | 主键 |
| `display_name` | string nullable | 用户昵称 |
| `timezone` | string | 例如 `Asia/Shanghai` |
| `language` | string | 例如 `zh-CN` |
| `age_band` | string nullable | 只保留年龄段，不保留不必要原值 |
| `job_or_school` | string nullable | 稳定身份描述 |
| `created_at` | timestamp | 创建时间 |
| `updated_at` | timestamp | 更新时间 |

索引建议：

- `pk(user_id)`
- `idx_user_profile_updated_at`

### 5.2 `user_preference`

用途：记录偏好、雷区和持续出现的话题倾向。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `pref_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `topic` | string | 例如 `coffee`、`late_night_calls` |
| `polarity` | enum | `like`、`dislike`、`avoid` |
| `confidence` | decimal | 0 到 1 |
| `source_turn_id` | string | 来源轮次 |
| `status` | enum | `active`、`superseded`、`deleted` |
| `updated_at` | timestamp | 最近更新时间 |

索引建议：

- `idx_pref_user_status`
- `idx_pref_user_topic`

当前 SQLite 实现说明：

- 主键使用 `memory_id`，与其他长期记忆类型保持统一。
- 除 `topic` / `polarity` 外，额外保留 `title`、`payload_json`、`first_seen_at`、`last_seen_at`、`last_recalled_at`，便于纠错、删除与召回审计。

#### `viewer_memory`

用途：保存用户长期画像、习惯、娱乐偏好和社交线索。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `memory_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `category` | enum | `formal_profile`、`habit`、`entertainment`、`routine`、`social` |
| `title` | string | 可直接展示给产品层的摘要标题 |
| `payload_json` | jsonb | 原文、摘要和结构化补充 |
| `confidence` | decimal | 0 到 1 |
| `status` | enum | `active`、`superseded`、`deleted` |
| `source_turn_id` | string | 来源轮次 |
| `first_seen_at` | timestamp | 首次识别时间 |
| `last_seen_at` | timestamp | 最近提及时间 |
| `last_recalled_at` | timestamp nullable | 最近召回时间 |

#### `user_stance`

用途：保存用户在重复话题上的稳定观点，避免下轮回复和既有立场打架。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `memory_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `topic` | string | 观点主题 |
| `title` | string | 可读标题 |
| `payload_json` | jsonb | 结构化 statement 和原句 |
| `confidence` | decimal | 0 到 1 |
| `status` | enum | `active`、`superseded`、`deleted` |
| `superseded_by` | string nullable | 新观点替代链路 |
| `source_turn_id` | string | 来源轮次 |
| `first_seen_at` | timestamp | 首次记录时间 |
| `last_seen_at` | timestamp | 最近提及时间 |
| `last_recalled_at` | timestamp nullable | 最近召回时间 |

### 5.3 `conversation_session`

用途：承载会话生命周期和端能力。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `session_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `channel` | enum | `app`、`web`、`test` |
| `status` | enum | `active`、`idle`、`closed` |
| `capabilities_json` | jsonb | 是否支持 TTS、Avatar、Push |
| `started_at` | timestamp | 开始时间 |
| `last_active_at` | timestamp | 最近活跃时间 |

### 5.4 `conversation_turn`

用途：记录每一轮输入输出和运行时结论，是排障与回放的最小单元。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `turn_id` | string | 主键 |
| `session_id` | string | 会话 ID |
| `user_id` | string | 用户 ID |
| `trace_id` | string | 追踪链路 |
| `input_text` | text | 用户输入 |
| `visible_reply_text` | text nullable | 最终回复文本 |
| `intent` | string | Thinker 产出 |
| `user_emotion_json` | jsonb | 主情绪和强度 |
| `need_search` | boolean | 是否触发搜索 |
| `interrupted` | boolean | 是否被打断 |
| `no_write` | boolean | 是否禁止写长期记忆 |
| `created_at` | timestamp | 创建时间 |
| `completed_at` | timestamp nullable | 完成时间 |

说明：

- `conversation_turn` 可以用于回放和分析，但不等同于长期记忆。

### 5.5 `session_summary`

用途：为当前和近期会话提供压缩上下文，不让模型被历史长文本拖垮。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `summary_id` | string | 主键 |
| `session_id` | string | 会话 ID |
| `user_id` | string | 用户 ID |
| `summary_text` | text | 压缩摘要 |
| `window_start_turn_id` | string | 起始轮次 |
| `window_end_turn_id` | string | 结束轮次 |
| `salience_score` | decimal | 重要性评分 |
| `created_at` | timestamp | 生成时间 |

### 5.6 `episodic_memory`

用途：记录用户生活中的关键事件，支撑承诺回访和共同时间线。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `memory_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `event_type` | string | 例如 `interview`、`exam`、`trip` |
| `value_json` | jsonb | 结构化事件内容 |
| `confidence` | decimal | 0 到 1 |
| `sensitivity` | enum | `normal`、`high`、`restricted` |
| `status` | enum | `active`、`superseded`、`deleted` |
| `first_seen_at` | timestamp | 首次识别时间 |
| `last_seen_at` | timestamp | 最近提及时间 |
| `last_recalled_at` | timestamp nullable | 最近召回时间 |
| `source_turn_id` | string | 来源轮次 |

索引建议：

- `idx_epi_user_status`
- `idx_epi_user_event_type`
- `idx_epi_last_recalled`

### 5.7 `relationship_memory`

用途：记录共同经历、专属梗、修复事件和高关系意义线索。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `rel_mem_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `shared_event` | text | 共同经历描述 |
| `significance` | decimal | 关系意义评分 |
| `status` | enum | `active`、`superseded`、`deleted` |
| `source_turn_id` | string | 来源轮次 |
| `first_seen_at` | timestamp | 首次记录时间 |
| `last_recalled_at` | timestamp nullable | 最近召回时间 |

### 5.8 `relationship_state`

用途：显式保存关系状态机，所有主动能力和称呼策略都依赖它。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `user_id` | string | 主键 |
| `affinity` | int | 亲近度 |
| `trust` | int | 信任度 |
| `warmth` | int | 温度感 |
| `friction` | int | 摩擦值 |
| `stage` | enum | `initial_contact`、`familiar`、`close`、`steady_companion`、`repairing` |
| `last_proactive_at` | timestamp nullable | 最近主动时间 |
| `proactive_suppress_until` | timestamp nullable | suppress 截止时间 |
| `updated_at` | timestamp | 更新时间 |

说明：

- 数值字段建议做边界钳制，例如 0 到 100。
- `stage` 切换必须由规则层计算，不允许客户端直接覆盖。

### 5.9 `mio_self_state`

用途：维护 Mio 自身的连续性，避免她永远只围着用户转。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `user_id` | string | 主键 |
| `today_mood` | string | 今日基调 |
| `diary_summary` | text | 她最近在想什么 |
| `pending_shares_json` | jsonb | 下一次适合分享的主题列表 |
| `topic_affinity_map_json` | jsonb | 她最近更想聊什么 |
| `recent_relationship_view` | text | 她对当前关系的主观感知 |
| `updated_at` | timestamp | 更新时间 |

### 5.10 `sensitive_vault`

用途：高敏感信息金库，保存密文和访问策略。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `secret_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `encrypted_payload` | bytes / text | 加密原文 |
| `summary_redacted` | text | 供策略判断的脱敏摘要 |
| `class` | enum | `health`、`finance`、`trauma`、`identity` |
| `access_policy_json` | jsonb | 访问控制策略 |
| `status` | enum | `active`、`deleted` |
| `created_at` | timestamp | 创建时间 |

说明：

- 默认不进入向量检索。
- 默认不外发到第三方模型。
- 普通聊天链路不会自动读取 `encrypted_payload`。

### 5.11 `proactive_plan`

用途：保存 Reflector 生成的主动候选，供调度器异步决策。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `plan_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `source_turn_id` | string | 来源轮次 |
| `type` | enum | `checkin`、`followup`、`share`、`repair` |
| `reason` | string | 触发依据 |
| `due_at` | timestamp | 计划触发时间 |
| `score_snapshot_json` | jsonb | 触发评分快照 |
| `status` | enum | `pending`、`delivered`、`cancelled`、`suppressed` |
| `created_at` | timestamp | 创建时间 |

### 5.12 `memory_audit_log`

用途：完整记录更正、删除、导出、访问和策略变化。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `audit_id` | string | 主键 |
| `user_id` | string | 用户 ID |
| `action` | enum | `create`、`update`、`correct`、`delete`、`export`、`access` |
| `actor` | enum | `system`、`user`、`admin` |
| `target_type` | string | 目标实体类型 |
| `target_id` | string | 目标主键 |
| `before_json` | jsonb nullable | 操作前快照 |
| `after_json` | jsonb nullable | 操作后快照 |
| `trace_id` | string | 链路追踪 |
| `created_at` | timestamp | 创建时间 |

## 6. 记忆写入规则

### 6.1 允许写入长期记忆的条件

满足以下任一条件时，才允许进入长期候选池：

- 用户明确给出稳定个人事实。
- 同一偏好被重复提及，且对未来互动有价值。
- 出现高情绪强度的重要事件，且需要后续回访。
- 形成高关系意义的共同经历。
- 用户明确说“记住这件事”。

### 6.2 默认不写入的内容

- 一次性闲聊废话。
- 未经确认的猜测。
- 搜索结果原文。
- 高敏感原文。
- 用户明确要求不要记住的内容。

### 6.3 写入评分

```text
memory_write_score =
0.30 * factuality_confidence
+ 0.25 * future_usefulness
+ 0.20 * user_importance_signal
+ 0.15 * relationship_significance
+ 0.10 * recency
- 0.25 * sensitivity_penalty_if_unclear
```

规则：

- `memory_write_score >= 0.68`：进入长期记忆。
- `memory_write_score < 0.68`：仅保留在 `session_summary`。
- 若 `no_write=true`，无条件跳过长期写入。

## 7. 记忆召回规则

### 7.1 召回输入

- 当前用户消息
- Thinker 的 `intent`
- 当前关系阶段
- 近期会话摘要
- 是否存在承诺回访或修复任务

### 7.2 召回优先级

1. 本轮显式相关的事件记忆
2. 近期未完成的承诺回访
3. 关系阶段强相关的关系记忆
4. 高频稳定偏好
5. Mio 自身状态中的待分享主题

### 7.3 召回防护

- `deleted` 和 `superseded` 记忆默认不召回。
- 高敏感信息只返回脱敏摘要或结构化标签。
- 同一轮召回数量必须受上限控制，避免“信息太多看起来反而不像记得”。

## 8. 纠错、删除与禁止写入

### 8.1 更正

- 将旧记录置为 `superseded`。
- 新记录以新的主键写入 `active`。
- 审计日志保留前后值。

### 8.2 删除

- 将目标记录置为 `deleted`。
- 停止召回。
- 若关联主动任务，联动取消。

### 8.3 禁止写入

- 在 `conversation_turn.no_write=true` 标记当前轮。
- Reflector 收到标记后直接跳过长期写入。
- 可选在短窗口内继承同类敏感话题的禁写策略。

## 9. 敏感信息治理

### 9.1 敏感分类

| 类别 | 示例 | 默认策略 |
| --- | --- | --- |
| `health` | 病史、复诊、诊断细节 | 原文加密，默认不召回原文 |
| `finance` | 收入、负债、账户信息 | 原文加密，禁止外发 |
| `trauma` | 创伤经历、极高风险个人史 | 原文加密，极限最小访问 |
| `identity` | 证件类、联系方式 | 原文加密，强审计 |

### 9.2 技术措施

- 字段级加密，密钥与业务库分离。
- 访问敏感金库必须通过单独策略检查。
- 所有敏感读写、删除、导出都有审计。
- 第三方模型请求前先做字段裁剪与脱敏。

## 10. 导出与删除能力

MVP 应至少支持：

- 导出记忆摘要
- 删除指定记忆
- 更正指定记忆
- 查看最近一次记忆变更记录

说明：

- 导出默认以摘要和结构化字段为主，不直接导出所有高敏感原文。

## 11. 数据质量指标

- `memory_precision_at_recall`
- `memory_correction_rate`
- `noise_write_rate`
- `deleted_memory_recall_count`
- `sensitive_access_count`
- `proactive_plan_cancelled_by_memory_delete`

## 12. MVP 验收标准

- 搜索结果不会直接进入长期记忆。
- 更正后的旧记忆不再在主召回链路命中。
- 删除后的记忆和关联主动任务同步失效。
- 高敏感信息默认不会进入普通聊天上下文。
- 所有更正、删除和导出动作都能按 `trace_id` 回放。
