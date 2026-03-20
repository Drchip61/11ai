# Mio MVP API 合同

## 1. 文档目标

本文档定义 Mio 端到端 MVP 的 HTTP 接口、SSE 事件、请求与响应结构、幂等规则、打断协议和错误码。目标是让客户端、网关、编排层和测试工具在同一份协议下联调。

## 2. 协议原则

- 所有输入请求都走 HTTP。
- 所有需要持续输出的场景默认走 HTTP SSE。
- API 以原生会话接口为主，兼容层接口为辅。
- 每个写请求都应支持幂等控制。
- 每轮输出都必须可追踪、可打断、可回放。

## 3. 认证与公共约定

### 3.1 Header

| Header | 必填 | 说明 |
| --- | --- | --- |
| `Authorization` | 是 | `Bearer <token>` |
| `X-Client-Request-Id` | 否 | 客户端自定义请求追踪 ID |
| `Idempotency-Key` | 写请求建议必填 | 防止重复提交 |
| `X-Session-Resume-From` | 否 | SSE 重连时使用上次事件 ID |
| `Content-Type` | 是 | `application/json` |

### 3.2 公共字段

| 字段 | 说明 |
| --- | --- |
| `user_id` | 用户标识 |
| `session_id` | 会话标识 |
| `turn_id` | 单轮消息处理标识 |
| `trace_id` | 贯穿全链路的追踪标识 |
| `request_id` | 单次 HTTP 请求标识 |
| `created_at` | 服务端时间戳 |

### 3.3 幂等规则

- `POST /sessions`
- `POST /messages`
- `POST /interrupt`
- `POST /memory/correct`

以上写接口都接受 `Idempotency-Key`。若同一用户、同一路径、同一键、同一请求体摘要重复提交，服务端返回第一次成功结果，不重复执行。

## 4. 原生会话接口

### 4.1 创建会话

`POST /v1/mio/sessions`

请求体：

```json
{
  "user_id": "u_001",
  "channel": "app",
  "locale": "zh-CN",
  "timezone": "Asia/Shanghai",
  "capabilities": {
    "tts": true,
    "avatar": true,
    "push": true
  },
  "metadata": {
    "platform": "ios"
  }
}
```

响应：

```json
{
  "session_id": "s_001",
  "event_stream_url": "/v1/mio/sessions/s_001/events",
  "conversation_state": "bootstrap",
  "relationship_stage": "initial_contact",
  "trace_id": "tr_001"
}
```

说明：

- 首版允许一个用户存在多个会话，但同一活跃端优先复用最近会话。
- 创建会话时不主动触发 Mio 发言，首条内容由用户或显式欢迎策略触发。

### 4.2 订阅事件流

`GET /v1/mio/sessions/{session_id}/events`

Query 参数：

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `cursor` | 否 | 从指定事件游标继续接收 |
| `replay` | 否 | 是否回放最近一次未完整结束的 turn，默认 `false` |

响应头：

```http
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
X-Accel-Buffering: no
```

行为约束：

- SSE 连接建立成功后，服务端可先发一个心跳或 `session.ready`。
- 客户端掉线重连时可带 `X-Session-Resume-From` 或 `cursor`。
- 同一会话允许多个订阅者，但只有一个主客户端负责用户交互。

### 4.3 发送用户消息

`POST /v1/mio/sessions/{session_id}/messages`

请求体：

```json
{
  "user_id": "u_001",
  "message_id": "msg_001",
  "input": {
    "type": "text",
    "text": "我今天面试完了，好累。"
  },
  "client_context": {
    "timezone": "Asia/Shanghai",
    "foreground": true
  },
  "options": {
    "expect_tts": true,
    "expect_avatar": true
  }
}
```

同步响应：

```json
{
  "accepted": true,
  "session_id": "s_001",
  "turn_id": "t_001",
  "trace_id": "tr_101",
  "stream_mode": "sse"
}
```

行为约束：

- 该接口只负责提交输入，不承载完整回复内容。
- 真实回复内容通过对应的 SSE 流输出。
- 若当前会话已有未完成 turn，网关应根据策略返回冲突、自动打断或串行排队。MVP 默认策略为“新输入自动触发打断，再开始新 turn”。

### 4.4 打断当前输出

`POST /v1/mio/sessions/{session_id}/interrupt`

请求体：

```json
{
  "user_id": "u_001",
  "turn_id": "t_001",
  "reason": "user_barge_in"
}
```

响应：

```json
{
  "accepted": true,
  "session_id": "s_001",
  "turn_id": "t_001",
  "interrupt_state": "requested"
}
```

行为约束：

- 服务端收到后必须尽快发出 `response.interrupted`。
- 若 turn 已完成，则返回成功但说明 `interrupt_state=ignored_already_completed`。

### 4.5 更正记忆

`POST /v1/mio/memory/correct`

请求体：

```json
{
  "user_id": "u_001",
  "memory_id": "mem_023",
  "correction": {
    "field": "city",
    "old_value": "上海",
    "new_value": "杭州"
  },
  "source": {
    "session_id": "s_001",
    "turn_id": "t_010"
  }
}
```

响应：

```json
{
  "accepted": true,
  "memory_id": "mem_023",
  "replacement_memory_id": "mem_204",
  "status": "superseded"
}
```

### 4.6 删除长期记忆

`DELETE /v1/mio/users/{user_id}/memory/{memory_id}`

响应：

```json
{
  "accepted": true,
  "memory_id": "mem_204",
  "status": "deleted"
}
```

### 4.7 列出用户记忆摘要

`GET /v1/mio/users/{user_id}/memory`

Query 参数：

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `category` | 否 | `profile`（别名到 `viewer`）、`viewer`、`preference`、`stance`、`episodic`、`relationship` |
| `status` | 否 | `active`、`superseded`、`deleted` |
| `limit` | 否 | 默认 20 |
| `cursor` | 否 | 翻页游标 |

说明：

- 该接口用于产品内“可见记忆”管理和导出前预览。
- 高敏感金库内容默认只展示脱敏摘要。

当前实现中的返回项包含：

- `memory_id`
- `category`
- `viewer_category`
- `topic`
- `polarity`
- `title`
- `payload`
- `status`
- `confidence`
- `source_turn_id`
- `last_seen_at`

### 4.8 重建向量索引

`POST /v1/mio/memory/reindex`

用途：

- 当 SQL 与向量层不一致时手动重建索引
- 当 style bank / static memory 资产更新后重新灌入检索层

响应：

```json
{
  "accepted": true,
  "status": "rebuilt",
  "collections": [
    "episodic",
    "relationship",
    "stance",
    "summary",
    "viewer"
  ]
}
```

## 5. 兼容层接口

### 5.1 OpenAI 风格文本接口

`POST /v1/chat/completions`

用途：

- SDK 快速接入
- A/B 压测
- 供应商替换与模型调试

约束：

- 兼容层默认只暴露文本相关字段。
- 不把 `mio.action`、`mio.tts.segment` 之类的原生事件硬塞到标准格式里。
- 若需要完整多模态体验，应使用原生会话接口。

示例请求：

```json
{
  "model": "mio-1v1-v1",
  "stream": true,
  "messages": [
    {
      "role": "system",
      "content": "You are Mio..."
    },
    {
      "role": "user",
      "content": "我今天面试完了，好累。"
    }
  ],
  "user": "u_001",
  "stream_options": {
    "include_usage": true
  },
  "metadata": {
    "session_id": "s_001"
  }
}
```

## 6. SSE 事件协议

### 6.1 事件封装

每个 SSE 事件均遵循：

```text
id: evt_001
event: response.created
data: {"session_id":"s_001","turn_id":"t_001","trace_id":"tr_101","ts":"2026-03-17T10:00:00Z"}
```

### 6.2 基础事件枚举

| event | 说明 | 是否必须 |
| --- | --- | --- |
| `session.ready` | SSE 通道已可用 | 否 |
| `response.created` | 一轮开始 | 是 |
| `response.output_text.delta` | 文本增量 | 是 |
| `response.output_text.done` | 文本输出结束 | 建议 |
| `tool.status` | 搜索或工具状态 | 按需 |
| `mio.emotion` | 主情绪和强度 | 建议 |
| `mio.action` | 表情与动作 | 按需 |
| `mio.tts.segment` | TTS 文本片段 | 按需 |
| `memory.notice` | 更正、删除或 no-write 提示 | 按需 |
| `response.interrupted` | 当前输出被打断 | 按需 |
| `response.completed` | 一轮完成 | 是 |
| `response.error` | 一轮失败 | 失败时必须 |
| `keepalive` | 连接保活 | 建议 |

### 6.3 事件数据定义

#### `response.created`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "trace_id": "tr_101",
  "request_id": "req_1001"
}
```

#### `response.output_text.delta`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "delta": "哼，我先帮你看一下。"
}
```

#### `tool.status`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "tool": "search",
  "status": "running",
  "progress_text": "改动有点多，我在筛重点。"
}
```

允许值：

- `queued`
- `running`
- `progress`
- `completed`
- `failed`

#### `mio.emotion`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "primary": "warm_caring",
  "level": 3,
  "confidence": 0.91
}
```

#### `mio.action`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "expression_id": "exp_soft_smile",
  "action_id": "lean_forward",
  "hold_ms": 1200
}
```

#### `mio.tts.segment`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "seq": 1,
  "text": "先坐下，我陪你缓一会儿。",
  "voice_style": "warm_3",
  "pause_map": [5, 12]
}
```

#### `memory.notice`

```json
{
  "session_id": "s_001",
  "turn_id": "t_010",
  "type": "memory_corrected",
  "memory_id": "mem_023"
}
```

#### `response.interrupted`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "reason": "user_barge_in"
}
```

#### `response.completed`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "finish_reason": "completed"
}
```

#### `response.error`

```json
{
  "session_id": "s_001",
  "turn_id": "t_001",
  "code": "SEARCH_TIMEOUT",
  "message": "search tool timed out",
  "retryable": true
}
```

### 6.4 事件顺序约束

1. `response.created`
2. 零个或多个 `mio.emotion` / `mio.action`
3. 零个或多个 `response.output_text.delta`
4. 按需穿插 `tool.status`
5. 按需穿插 `mio.tts.segment`
6. 单轮结束时发送 `response.completed` 或 `response.error`

若发生打断，则：

1. `response.interrupted`
2. 停止新的文本 delta
3. 进入后处理
4. 发送 `response.completed`，其 `finish_reason=interrupted`

## 7. 错误码

| code | HTTP 状态 | 说明 | 是否可重试 |
| --- | --- | --- | --- |
| `UNAUTHORIZED` | 401 | 鉴权失败 | 否 |
| `FORBIDDEN` | 403 | 用户无访问权限 | 否 |
| `SESSION_NOT_FOUND` | 404 | 会话不存在 | 否 |
| `MEMORY_NOT_FOUND` | 404 | 记忆不存在 | 否 |
| `TURN_CONFLICT` | 409 | 当前会话存在未处理冲突 | 是 |
| `INVALID_REQUEST` | 422 | 参数错误 | 否 |
| `RATE_LIMITED` | 429 | 命中限流 | 是 |
| `SEARCH_TIMEOUT` | 504 | 搜索超时 | 是 |
| `DOWNSTREAM_UNAVAILABLE` | 503 | 下游模型或工具不可用 | 是 |
| `INTERNAL_ERROR` | 500 | 未知内部错误 | 视场景 |

## 8. 幂等与重试语义

### 8.1 发送消息

- 若客户端超时但服务端已接收，客户端可以用同一 `Idempotency-Key` 重试。
- 服务端应返回相同 `turn_id`，避免生成多个并行 turn。

### 8.2 SSE 重连

- 客户端断线后携带 `cursor` 重连。
- 服务端可以回放最近未确认事件，但不应重复回放已确认的完成态事件。

### 8.3 打断请求

- 打断请求允许幂等重放。
- 已结束的 turn 再打断，不报错，只返回忽略态。

## 9. 安全与隐私约束

- SSE 事件中不输出高敏感原文。
- `memory.notice` 只发操作结果，不发敏感前后值。
- 搜索返回的来源链接可按产品策略选择是否向端上完全暴露。
- 所有更正、删除和导出动作都必须带审计追踪。

## 10. MVP 联调验收

- 客户端能完成创建会话、发送消息、订阅 SSE、打断当前 turn 的完整闭环。
- 搜索场景下，ACK、Progress、Final 能在同一 SSE 流中按顺序收到。
- 记忆更正和删除接口能影响后续召回结果。
- 断线重连不会让同一轮事件无限重复。
