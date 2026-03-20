# Mio MVP 运行时架构

## 1. 文档目标

本文档定义 Mio 端到端 MVP 的运行时服务拆分、核心编排链路、状态流转、失败退化和观测要求。目标是让研发团队可以基于统一架构实现“HTTP 输入 + SSE 流式输出”的长期陪伴主系统。

## 2. 架构原则

- 兼顾生态兼容和产品表达：外层保留标准 HTTP 接口，内层用原生事件总线承载文本、工具状态和多模态事件。
- 编排先于模型：系统先做结构化判断，再决定回复、工具和记忆动作，不让用户输入直接穿透到 LLM。
- 状态先于文案：关系阶段、记忆结果、主动资格和情绪协议都必须是显式状态。
- 长链路可观测：每轮对话必须具备 `trace_id`、`request_id`、`session_id`、`turn_id`。
- 失败可退化：任何子服务失败，都要优先保住“用户看见被接住”。

### 当前实现补充

- 当前主线已经落地为 `FastAPI + SQLite + SessionEventBus + DialogueOrchestrator`。
- `ContextAssembler` 现已串入：
  - SQL 状态读取
  - `MemoryRuntime / MemoryRetriever`
  - `StyleBank`
- `Speaker` 现已支持 `PromptLoader + persona assets + LLM Speaker`，并保留启发式兜底。
- `Reflector` 现已支持 viewer / preference / stance / episodic / relationship 的分层抽取，以及交互摘要 / 周期摘要的小模型入口。

## 3. 逻辑总览

```mermaid
flowchart LR
    Client[Client] -->|HTTP POST| ApiGateway[ApiGateway]
    Client -->|HTTP SSE| EventStream[EventStream]
    ApiGateway --> SessionStore[SessionStore]
    ApiGateway --> Orchestrator[DialogueOrchestrator]
    Orchestrator --> Thinker[Thinker]
    Orchestrator --> ContextAssembler[ContextAssembler]
    ContextAssembler --> MemoryService[MemoryService]
    ContextAssembler --> StateStore[RelationshipStateStore]
    ContextAssembler --> MioState[MioSelfStateStore]
    Orchestrator --> SearchService[SearchService]
    Orchestrator --> Speaker[Speaker]
    Orchestrator --> EmotionMapper[EmotionMapper]
    Orchestrator --> Reflector[Reflector]
    Reflector --> MemoryService
    Reflector --> ProactiveScheduler[ProactiveScheduler]
    Orchestrator --> Analytics[AnalyticsEval]
    Speaker --> EventStream
    EmotionMapper --> EventStream
    SearchService --> EventStream
    EventStream --> Client
```

## 4. 服务拆分

### 4.1 API Gateway

职责：

- 鉴权、限流、路由和幂等控制。
- 接收 `POST /messages`、`POST /interrupt` 等写请求。
- 管理 SSE 连接与事件回放游标。
- 注入 `trace_id` 并把它贯穿到全链路。

MVP 必须上线。

### 4.2 Dialogue Orchestrator

职责：

- 管理单轮会话生命周期。
- 串联 Thinker、上下文召回、Speaker、Emotion Mapper、Reflector。
- 控制 ACK、搜索、Final 的输出顺序。
- 在打断、超时和错误场景中做统一裁决。

MVP 必须上线，它是首版最核心的“关系编排层”。

### 4.3 Thinker

职责：

- 将用户输入解析为结构化判断。
- 产出 `intent`、`user_emotion`、`need_search`、`need_memory_read`、`safety_flags`、`followup_style`。
- 决定本轮是否进入搜索链路、记忆纠错链路或安全分流。

Thinker 产出只给系统使用，不直接暴露给用户。

### 4.4 Context Assembler

职责：

- 聚合最近会话摘要、长期记忆、关系状态、Mio 自身状态。
- 通过 `MemoryRetriever` 从 `summary / episodic / relationship / viewer / stance / static_memory` 中召回相关上下文。
- 通过 `StyleBank` 按情境检索少量风格示例。
- 根据 Thinker 判断控制召回深度，避免无差别塞入上下文。
- 对高敏感信息执行字段裁剪，默认不透传原文。

### 4.5 Memory Service

职责：

- 提供长期记忆查询、写入、纠错、删除和审计。
- 管理 `session_summary` 与长期记忆的分层。
- 维护 `SQLite 真相源 + Chroma 检索索引` 双层结构。
- 提供索引重建能力，保证 SQL 与向量层一致。

### 4.6 Search Service

职责：

- 执行联网搜索或实时信息查询。
- 标准化外部结果，输出 `facts`、`sources`、`freshness`、`confidence`。
- 通过事件总线回推 `tool.status`。

### 4.7 Speaker

职责：

- 结合角色规则、当前上下文和工具结果生成可见回复。
- 读取 `base_instruction`、`anti_injection`、`persona system_prompt`、`character_profile` 与 style bank 示例。
- 输出 `visible_reply` 与隐藏分析。
- 保证首句 ACK、Final 结论与 Mio 人设一致。

### 4.8 Emotion Mapper

职责：

- 将 Speaker 输出映射为统一情绪协议。
- 产出 `primary_emotion`、`emotion_level`、`expression_id`、`action_id`、`tts_style`。
- 当映射置信度不足时，回退到中性方案。

### 4.9 Reflector

职责：

- 在回复完成后判断本轮有哪些东西值得写入长期记忆。
- 把交互拆成 `interaction summary`、`viewer rewrite`、`preference extraction`、`stance extraction`、`periodic summary` 等子步骤。
- 计算 `relationship_delta`。
- 生成 `proactive_plan`。
- 确保“每轮不是结束，而是下一轮的准备”。

### 4.10 Proactive Scheduler

职责：

- 接收 Reflector 生成的主动候选任务。
- 基于预算、冷却、安静时段、忽略历史和关系阶段做异步调度。
- 记录主动消息派发结果和后续回应结果。

### 4.11 Analytics / Eval

职责：

- 收集 `latency`、`tool usage`、`memory hit`、`proactive acceptance` 等指标。
- 支持按 `trace_id` 回放整轮事件。
- 为离线评测和线上告警提供原始数据。

## 5. 单轮运行时状态机

```mermaid
flowchart TD
    Created[TurnCreated] --> Thinking[Thinking]
    Thinking --> ContextReady[ContextReady]
    ContextReady --> Acking[AckStreaming]
    Acking --> ToolRunning[ToolRunning]
    Acking --> Finalizing[Finalizing]
    ToolRunning --> Finalizing
    Finalizing --> Reflecting[Reflecting]
    Reflecting --> Persisted[Persisted]
    Persisted --> Completed[Completed]
    Thinking --> Failed[Failed]
    ContextReady --> Failed
    ToolRunning --> Interrupted[Interrupted]
    Finalizing --> Interrupted
    Interrupted --> Reflecting
```

状态说明：

- `TurnCreated`：接收到消息，已创建 `turn_id`。
- `Thinking`：Thinker 正在生成结构化判断。
- `ContextReady`：上下文已组装完毕。
- `AckStreaming`：首段 ACK 已开始向用户推送。
- `ToolRunning`：搜索或其他工具在后台执行。
- `Finalizing`：生成最终回复与多模态计划。
- `Reflecting`：写摘要、记忆、关系状态和主动计划。
- `Persisted`：本轮关键后处理已落盘。
- `Completed`：完成事件已发送。
- `Interrupted`：用户打断，本轮进入受控中止。
- `Failed`：系统失败并已走兜底。

## 6. 主链路编排

### 6.1 标准文本回合

1. Gateway 接收写请求，校验鉴权与幂等键。
2. Session Store 绑定 `session_id`、`turn_id`、`trace_id`。
3. Thinker 执行前置分析。
4. Context Assembler 基于分析结果召回上下文。
5. Speaker 生成首段可见回复与隐藏分析。
6. Emotion Mapper 生成第一批情绪和动作事件。
7. 若无搜索，直接生成 Final。
8. Reflector 评估记忆、关系变化和主动计划。
9. Memory Service 写入摘要和长期记忆。
10. Event Stream 推送 `response.completed`。

### 6.2 搜索回合

1. Thinker 判定 `need_search=true`。
2. Speaker 先生成 ACK，并通过 Event Stream 立即输出。
3. Search Service 后台执行并持续回推 `tool.status`。
4. 工具结果返回后，Speaker 生成 Final。
5. Reflector 记录“关心的话题”和“是否需要后续回访”，不写搜索原文。

### 6.3 记忆纠错回合

1. Thinker 判定 `intent=memory_correction`。
2. Orchestrator 走 Memory Service 定位旧记忆。
3. Speaker 发出确认或回执。
4. Reflector 不再做普通候选写入，而是执行纠错审计闭环。

## 7. 并发与异步策略

### 7.1 同步链路内允许并行的部分

- ACK 输出与 Search Service 执行可以并行。
- Context Assembler 读取摘要、长期记忆和关系状态可以并行。
- 生成 Final 时，Emotion Mapper 可在文本段落完成后并行做映射。

### 7.2 必须串行的部分

- Thinker 必须先于上下文召回。
- Final 必须等待工具结果稳定后才能生成。
- Reflector 必须在用户可见回复基本完成后运行，避免把中间态写入长期记忆。

### 7.3 异步链路

- 主动调度完全异步，不阻塞同步对话。
- 审计落盘可异步重试，但删除和更正动作的主状态更新必须同步确认。

## 8. 事件总线与输出层

### 8.1 为什么要有原生事件总线

如果只返回纯文本流，客户端无法稳定同步文本、搜索状态、动作和 TTS 片段。Mio 作为陪伴产品，等待体验本身就是体验的一部分，所以输出必须是事件化的。

### 8.2 事件顺序约束

- 每轮必须先发 `response.created`。
- 首条文本 delta 之前应已有基础上下文，如 `turn_id`。
- `tool.status=running` 只能出现在 ACK 之后。
- `response.completed` 或 `response.error` 是单轮结束标记，二者只能出现一个。
- 若被打断，先发 `response.interrupted`，再走后处理收尾。

## 9. 失败退化策略

| 失败点 | 用户侧表现 | 系统退化 |
| --- | --- | --- |
| Thinker 超时 | 仍需收到回复 | 使用保守默认策略，按普通聊天处理 |
| Memory Service 超时 | 不影响本轮交流 | 仅使用最近消息摘要，跳过长期写入 |
| Search Service 失败 | 不能直接静默 | 用角色化语气说明查找受阻，并给出当前能确定的内容 |
| Emotion Mapper 失败 | 不应乱动或错脸 | 回退到中性情绪和 idle |
| Reflector 失败 | 不应影响本轮完成 | 标记为后处理待重试，禁止不完整记忆写入 |

## 10. 观测与诊断

### 10.1 每轮必打的链路字段

- `request_id`
- `trace_id`
- `session_id`
- `turn_id`
- `user_id`
- `model_version`
- `prompt_version`
- `relationship_stage`

### 10.2 关键延迟指标

- `ack_latency_ms`
- `first_delta_latency_ms`
- `tool_start_latency_ms`
- `tool_total_latency_ms`
- `final_completion_latency_ms`
- `postprocess_latency_ms`

### 10.3 质量指标

- `memory_write_attempt_count`
- `memory_write_accept_count`
- `memory_correction_count`
- `proactive_plan_created_count`
- `interrupt_count`
- `fallback_count_by_service`

## 11. MVP 技术边界

- 首版不要求多活部署，但必须支持服务拆分。
- 首版可以用单模型承担 Thinker 和 Speaker，只要在逻辑上保持两段输出契约。
- 首版 TTS 和 Avatar Gateway 可以保留适配层，不必一开始绑定具体厂商。
- 首版允许搜索服务较简单，但输出格式必须标准化，否则后续编排会越来越乱。
