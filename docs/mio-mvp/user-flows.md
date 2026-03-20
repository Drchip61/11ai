# Mio MVP 核心用户流程

## 1. 文档目标

本文档把 `overview.md` 中冻结的产品原则拆成端到端可执行流程，覆盖冷启动、单轮对话、搜索型对话、记忆纠错、主动回访和打断能力。目标是让产品、后端、客户端和对话工程都能按同一套时序理解系统。

## 2. 流程总原则

- 所有流程都遵循“先接住，再分析，再推进”。
- 所有需要等待的流程都必须有即时反馈，不能让用户面对静默。
- 所有会影响长期关系的行为都必须留下状态更新或审计记录。
- 所有高打扰风险的行为都必须经过预算、冷却或显式用户授权。

## 3. Flow 0：冷启动与首次会话

### 3.1 目标

在不打断沉浸的前提下，完成最小初始化，让系统具备首轮对话、基础记忆和后续主动能力所需的最小数据。

### 3.2 前置条件

- 用户首次打开 App。
- 客户端已拿到匿名或正式 `user_id`。
- 客户端能提供 `timezone`、`locale`、设备平台和推送权限状态。

### 3.3 流程

1. 客户端调用 `POST /v1/mio/sessions` 创建会话。
2. 服务端返回 `session_id`、`event_stream_url`、`conversation_state=bootstrap`。
3. 客户端立即建立 `GET /v1/mio/sessions/{session_id}/events` SSE 连接。
4. 用户发送第一条消息，消息体带上 `user_id`、`timezone`、可选昵称。
5. Orchestrator 识别为冷启动场景：
   - 初始化 `user_profile` 基础字段。
   - 初始化 `relationship_state.stage=initial_contact`。
   - 初始化 `mio_self_state` 默认值。
6. Speaker 生成首轮回复，语气保持克制，不使用过度亲密称呼。
7. Reflector 只在事实明确时写入长期记忆；其余进入 `session_summary`。
8. 如果用户允许通知，系统记录后续主动能力可用；否则只保留站内主动。

### 3.4 流程输出

- 建立一条可继续使用的会话。
- 形成最小用户画像。
- 完成首轮关系状态初始化。

### 3.5 验收标准

- 首轮不出现客服化自我介绍。
- 首轮不出现过度亲密表达。
- 首轮结束后能稳定读取 `timezone` 和 `relationship_state.stage`。

## 4. Flow 1：普通单轮对话

### 4.1 目标

处理闲聊、情绪表达和轻建议等不依赖外部搜索的对话，让每轮都既能自然回应，又能为下一轮积累关系资产。

### 4.2 核心时序

```mermaid
sequenceDiagram
    participant User
    participant App
    participant Api as ApiGateway
    participant Orch as DialogueOrchestrator
    participant Thinker
    participant Memory as MemoryService
    participant Speaker
    participant Reflector

    User->>App: 输入消息
    App->>Api: POST /messages
    Api->>Orch: 创建 turn
    Orch->>Thinker: 前置分析
    Thinker-->>Orch: intent, emotion, need_search=false
    Orch->>Memory: 读取 session_summary 和长期记忆
    Memory-->>Orch: context bundle
    Orch->>Speaker: 生成 ACK + 最终回复
    Speaker-->>Api: visible_reply + emotion plan
    Api-->>App: SSE 文本与情绪事件
    Orch->>Reflector: 后置反思
    Reflector-->>Orch: memory_candidates, relationship_delta, proactive_plan
    Orch->>Memory: 写入摘要与长期记忆
```

### 4.3 流程

1. API Gateway 接收用户消息并分配 `turn_id` 和 `trace_id`。
2. Thinker 产出结构化判断：
   - `intent`
   - `user_emotion`
   - `need_search`
   - `need_memory_read`
   - `followup_style`
   - `safety_flags`
3. Orchestrator 召回上下文：
   - 最近会话摘要
   - 相关长期记忆
   - 当前关系状态
   - Mio 自身状态
4. Speaker 生成用户可见回复和系统隐藏分析。
5. Emotion Mapper 根据回复内容和隐藏分析映射情绪、动作和 TTS 风格。
6. Reflector 决定：
   - 是否写长期记忆
   - 关系状态如何增减
   - 是否安排后续回访

### 4.4 状态更新

- 总是写入 `conversation_turn` 和 `session_summary`。
- 只有达到阈值的内容进入长期记忆。
- 每轮都允许更新 `relationship_state`，但单轮变化幅度受限。

### 4.5 异常处理

- 若 Memory Service 超时，先退化为近期会话摘要，不阻塞本轮回复。
- 若 Emotion Mapper 置信度不足，回落到中性表情与 `idle` 动作。
- 若 Reflector 失败，本轮回复照常结束，但后台标记为 `postprocess_retryable`。

## 5. Flow 2：搜索型对话

### 5.1 目标

让用户在需要联网、查事实或查实时信息时，感受到 Mio 在陪着处理问题，而不是把等待暴露成接口延迟。

### 5.2 适用场景

- 用户提到“今天、最近、现在、最新”等时效词。
- 用户明确说“你查一下”。
- Thinker 对答案置信度不足。
- 问题涉及版本、政策、价格、新闻、赛事、公司动态等。

### 5.3 三段式体验

| 阶段 | 时间目标 | 用户感知目标 | 输出要求 |
| --- | --- | --- | --- |
| ACK | 0 到 300ms | 被接住 | 输出一小段角色化接话 |
| Progress | 超过 1.2s | 不焦虑、不出戏 | 输出简短进度反馈 |
| Final | 工具完成后 | 拿到结构化结果 | 输出结论、建议和后续追问 |

### 5.4 核心时序

```mermaid
sequenceDiagram
    participant User
    participant App
    participant Api as ApiGateway
    participant Orch as DialogueOrchestrator
    participant Search as SearchService
    participant Speaker
    participant SSE as EventStream

    User->>App: 问实时问题
    App->>Api: POST /messages
    Api->>Orch: 创建搜索型 turn
    Orch->>Speaker: 生成 ACK
    Speaker-->>SSE: response.output_text.delta
    Orch->>Search: 发起搜索
    Search-->>SSE: tool.status running
    Search-->>SSE: tool.status progress
    Search-->>Orch: 标准化结果
    Orch->>Speaker: 生成 Final
    Speaker-->>SSE: 文本、情绪、动作、TTS
    SSE-->>App: response.completed
```

### 5.5 流程

1. Thinker 判断 `need_search=true`。
2. Speaker 先生成一句简短 ACK，例如“哼，我先帮你看一下。”
3. SSE 立即推送：
   - `response.created`
   - `response.output_text.delta`
   - `mio.emotion`
   - 必要时 `mio.action`
4. Search Service 并行执行搜索、重排和摘要。
5. 若搜索耗时超过阈值，推送 `tool.status` 和一条 Progress 文本。
6. Search Service 返回标准化结构：
   - `facts`
   - `sources`
   - `confidence`
   - `freshness`
7. Speaker 根据工具结果输出 Final，不把搜索结果直接写入长期记忆。
8. Reflector 只记录“用户关心了这类主题”或“后续需要回访”的信息，不记录搜索原文。

### 5.6 验收标准

- ACK 在 300ms 内可见。
- 搜索超过 1.2s 时必有 Progress。
- Final 有结构化重点，不是搜索结果原文堆叠。
- 搜索结果不会直接进入长期记忆库。

## 6. Flow 3：记忆更正、删除与禁止写入

### 6.1 目标

让用户对长期记忆拥有可见控制权。只有当用户相信系统可纠错、可删除、可禁止写入时，才会愿意给出更多真实输入。

### 6.2 入口

- 会话中自然语言触发，例如“你记错了”“别记这个”“这件事别再提了”。
- 独立记忆管理入口。

### 6.3 更正流程

1. Thinker 识别 `intent=memory_correction`。
2. Orchestrator 从候选记忆中定位被更正项。
3. 系统生成确认型回复，避免误改。
4. 用户确认后：
   - 原记忆状态改为 `superseded`
   - 新记忆写为 `active`
   - 审计日志写入 `before_json` 和 `after_json`
5. 关系状态不因纠错本身扣分，但会记录一次“纠错事件”用于质量评估。

### 6.4 删除流程

1. 用户明确表达删除意图。
2. 系统定位目标记忆并回执删除范围。
3. 删除后：
   - 目标记忆标记为 `deleted`
   - 默认停止召回
   - 审计日志记录删除动作
4. 若该记忆关联了未来回访任务，对应任务自动取消。

### 6.5 禁止写入流程

1. 用户表达“别记这种话”。
2. 系统将当前 turn 标记为 `no_write=true`。
3. Reflector 直接跳过长期写入，仅更新临时摘要。
4. 若识别到同类敏感表达，可在短窗口内沿用 `no_write` 策略。

### 6.6 验收标准

- 更正后旧值不能在后续主召回链再次出现。
- 删除后相关主动回访任务自动失效。
- “别记这种话”在本轮立即生效，不等待异步任务。

## 7. Flow 4：主动回访

### 7.1 目标

让主动消息成为“被期待的再次出现”，而不是“系统在刷存在感”。

### 7.2 触发条件

- 约定回访，例如面试、考试、旅行、复诊。
- 情绪追踪，例如上轮明显低落、焦虑、失眠。
- 未完话题续聊。
- Mio 自我分享槽位已准备好，且近期适合打扰。
- 关系修复需求。

### 7.3 调度判断

主动消息必须同时通过以下约束：

- 命中日预算。
- 不在安静时段。
- 最近没有连续两次未回应。
- 用户没有显式表达“别老发”。
- 当前关系阶段允许该类主动。

### 7.4 核心流程

```mermaid
flowchart TD
    Reflector[Reflector] --> PlanSaved[保存 proactive_plan]
    PlanSaved --> Scheduler[ProactiveScheduler]
    Scheduler --> ScoreCheck{trigger_score\n达到阈值?}
    ScoreCheck -->|是| QuietCheck{在 quiet_hours?}
    ScoreCheck -->|否| Hold[延后或取消]
    QuietCheck -->|是| Delay[延后到下一可用窗口]
    QuietCheck -->|否| BudgetCheck{预算和 suppress 允许?}
    BudgetCheck -->|否| Hold
    BudgetCheck -->|是| Compose[生成主动消息]
    Compose --> Deliver[发送站内或推送]
    Deliver --> Audit[记录派发日志]
```

### 7.5 发送后的处理

- 24 小时内若收到正向回应，记录为 `accepted`。
- 连续两次发送未回应，进入 `suppress 48h`。
- 若用户明确拒绝，进入更长 suppress，并下调关系阶段中的主动权限。

### 7.6 验收标准

- 新用户默认日预算不超过 1 次。
- 熟悉阶段默认日预算不超过 2 到 3 次。
- 夜间默认静默。
- 主动消息必须能追溯到具体触发依据。

## 8. Flow 5：打断能力

### 8.1 目标

当 Mio 正在输出文本、TTS 或动作时，用户可以立即打断，避免系统显得僵硬、吵闹或抢话。

### 8.2 触发方式

- 用户点击“打断”按钮。
- 用户新输入覆盖当前输出。
- 语音模式下检测到用户开始说话。

### 8.3 流程

1. 客户端调用 `POST /v1/mio/sessions/{session_id}/interrupt`。
2. Gateway 标记当前 `turn_id` 为 `interrupt_requested`。
3. Event Stream 立即推送 `response.interrupted`。
4. TTS Gateway 停止当前音频播放。
5. Avatar 层停止未完成动作并回退到安全 idle。
6. Orchestrator 终止当前 turn 的后续 delta 推送。
7. Reflector 在后处理阶段跳过对半句内容的长期记忆写入。
8. 新输入创建新的 `turn_id`，并引用被打断的 `parent_turn_id`。

### 8.4 验收标准

- 用户触发打断后 200ms 内前端能停止当前播报。
- 被打断的半句不会被当成完整答复写入长期记忆。
- 新一轮输入不需要等待旧一轮后台完全结束。

## 9. 边界与兜底

### 9.1 风险场景统一处理

- 搜索失败：保留角色化说明，给出“我先说当前能确定的部分”。
- 记忆服务失败：本轮按短期上下文继续，但禁用长期写入。
- 主动派发失败：不重试轰炸，只记录失败并等待下一个窗口。
- 映射失败：回退到中性表情和 idle 动作，不频繁说“还没学会”。

### 9.2 统一验收问题

- 用户有没有在每个等待点都得到反馈？
- 用户有没有在每个关系动作上获得控制权？
- 系统有没有把本轮转化成下一轮的准备，而不是直接结束？
