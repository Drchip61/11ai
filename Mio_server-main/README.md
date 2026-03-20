# YYAssistant server

## Quick Start

```bash
# Main server (pipeline)
uvicorn server_fastapi:app --reload --host 0.0.0.0 --port 8000

# WebRTC server (bridges WebRTC clients to pipeline)
python server_webrtc.py --port 18082 --main-server http://localhost:8000
```

## Architecture

```
Client (WebRTC)
  ↕ audio/video/DataChannel
server_webrtc.py (port 18082)
  ↕ WebSocket
server_fastapi.py (port 8000)
  ↕ Pipeline
Modules (ASR → LLM → TTS → FrameSplitter → ...)
```

- **server_fastapi.py**: Pipeline server. Manages client registration, pipeline initialization, and message routing via WebSocket.
- **server_webrtc.py**: Pure WebRTC bridge. Converts between WebRTC tracks and pipeline WebSocket messages. Does NOT handle registration or pipeline init — clients must call the main server's REST API for that.

### WebRTC Client Flow

1. `POST /register/` + `POST /init_pipeline/{client_id}` on main server
2. `POST /offer/{client_id}` on WebRTC server (SDP exchange)
3. Send/receive audio, video, DataChannel signals
4. `POST /unregister/` on main server when done

### Audio-Video Synchronization

Audio (48kHz/960=50fps) and video (30fps) are grouped into 100ms atomic sync units:
- 5 audio frames + 3 video frames = 1 group
- Groups are packed/unpacked by FrameSplitter (pipeline) and GroupDispatcher (WebRTC server)
- Both tracks share a wall-clock start time for drift-free timing

# 工作流

我们限定输入的工作流符合以下条件：

1. 是一张有向无环图（DAG）
2. 有且仅有一个入口，一个出口
3. 与深度优先调度顺序一致
4. 每个节点的输出仅和这个节点已经接收到的消息有关

我们可以证明，这样的工作流可以被写成一个线性流程，即若干个节点从入口开始首尾相接直至出口，证明如下：

1. 我们必定可以找到一种拓扑排序，使得每一个节点必定连向比他编号更大的节点，我们将其按照拓扑排序排成一排
2. 每个节点输出的时候，我们可以给请求打上标记，表明这个节点要输出至的节点编号
3. 这个消息传到下一个节点时，只需检测是否为目标节点，如果不是就跳过

这样做的一个弊端是：每个消息会被阻塞在上一个消息处理的最末尾（比如说上一消息的最末尾在被 A 处理，那么这个消息的任何部分都不会被先与 A 的节点处理，哪怕有些节点可以是和 A 并列的）。原因是两个节点即使是并列的，我们也给他强行规定了拓扑顺序。这个在正常情况下不会有太多问题，因为速度瓶颈节点往往是确定的，我们只要对于所有并列节点，将速度慢的节点排在靠后的位置即可。最优的做法是给 DAG 划分层次组，每组之间有严格拓扑顺序，而每组内部互相等价，每个消息都会被阻塞在下一个层次组的位置。

为了流程的便利性，我们允许控制通道的信号直接发送给 client 而独立于数据通道，实质上就是超车通道，只不过这个超车只能直接送到最终输出，一般只用作信号监控使用。

# 配置文件

通常情况下，我们可以人为地仅保留会对之后节点处理有用的信息，以节省传输带宽。在完整流程图已知的情况下，每个节点可以知道需要保留哪些信息，所以我们让每个节点来选择需要保留哪些历史信息，丢弃哪些。为此，我们设计了如下的流程图配置方案

1. 按照排序，每个节点使用的处理函数
2. 输入变量对应的所有之前节点的输出变量（带有节点编号）
3. 可以输出至的节点编号
4. 其他节点相关配置

例如，某个 5 号节点的配置可能如下：

```json
{
    "node_id": 5,
    "function": "call_func_xxx",
    "config": {
        "input_vars": [
            {
                "input_name": "input1",
                "sources": ["2_aaa", "4_aaa"]
            },
            {
                "input_name": "input2",
                "sources": ["2_bbb", "4_bbb"]
            },
        ],
        "pass_vars": [
            {
                "sources": ["2_xxx", "4_xxx"],
                "targets": ["5_output_pass"]
            }
        ],
        "output_vars": [
            {
                "output_name": "output1",
                "targets": ["5_output_xxx"]
            },
            {
                "output_name": "output2",
                "targets": ["5_output_yyy"]
            }
            ],
        "next_nodes": [7, 11],
        "other_seetings": "func_xxx_example_settings"
    }
},
```

这个节点在输出的时候会在请求中标明自己的节点标号和目标节点，例如：

```json
{ "destination": "11", "5_output_xxx": "example_xxx", "5_output_yyy": "example_yyy" }
```

注意因为系统的原始输入算是 0 号，所以编号从 1 开始，同时最终节点的输出不加节点编号，1 号节点的输入也是与客户端传入的变量有关。这套 pipeline 也支持非连续编号，只要编号是单调递增的即可。实现中，我们认为没有 destination 的信息或者 destination 为 -2 默认被紧邻的一个节点处理，destination 为 -1 的节点被最终节点处理

# Signal 信号

同时为了增加灵活性，也为了配置更加简洁，我们定义了一个 signal 的默认参数，这个参数如果存在于前序信息中，它会自动被提取。而每个节点可以可以写入需要 catch 的 signal 参数，比如语言模型节点 A 接入了处理语言模型输出的节点 B, A 会抛出 EoS 的 signal，B 会 catch 这个信号，因为这是内置的逻辑，不需要在配置文件中写出。（也因此所有节点需要注意 signal 信号的命名统一性和区分性，让需要被处理的信号被接受，不需要被处理的信号能被放行）

如果一个 signal 信息到达某个节点，但是这个节点并不 catch 这个信号，那么这个信号会被**删除 destination 信息后直接被传往下一个节点**，请注意 signal 信号的路由，必要的时候可以专门写一个节点来处理或者遗弃 signal 信号。这么做的原因是：如果我有一个信号希望它能直接被 client 接收，那么直接抛出即可，只要后续没有节点特定要 catch 这个信号，那么就可以一直传到 client。

# 时间戳

为了处理打断，我们给每个信息都加上了时间戳，时间戳为服务器接收到该信息的时间，并且保持不变地一直被传递下去（timestamp 信息也是默认参数，不需要手动处理，但是每个节点也保留对时间戳信息进行加工地权利）。接收到打断信号时，每个节点都会从旁路（跳过队列）直接收到打断信号和相应的时间戳，节点在后续处理时会抛弃所有早于当前接收到的最新打断时间戳的信息。

处理节点会在开始处理信息时检查时间戳，而最终的发送节点（至 client）会在发送前检查，保证服务端不会发送已经被取消的信息。

时间戳优先使用客户端传入的值，如果客户端未传入时间戳，服务端会以 `time.time()` 作为 fallback。

# 语言模型

对于语言模型，这边暂时采用了模块而非流程的处理方案，设置了 HistoryManager 负责：

1. 加载历史记录
2. 根据设置修改历史记录
3. 用指定格式保存历史记录

StreamCutter 负责把语言模型流式输出截断为一个个短句，并附加指定格式（例如提取动作以及标签标签）

语言模型模块负责和语言模型交互

# LoreBooks

我们使用了 LoreBooks 来配置角色信息，格式如下：

```json
{
    "data": [
        {
            "name": "test_name", //memo
            "strategy": "constant", //constant, keywords, vertorized, both
            "position": "0", //0 for the beginning, -1 for the end
            "role": "system", //system, user, assistant
            "order": 0, //the smallest the first, the largest the last
            "probability": 1, //probability to be activated
            "keywords": ["xxx"], //search keywords
            "vectorization_keywords": ["yyy"],
            "context_length": 2, //keyword search length in history, default is 2 (last answer and current question)
            "threshold": 0.5, //vector database similarity threshold
            "logic": "and_any", //and_any, and_all, not_any, not_all
            "case_sensitive": true, //true, false, use_global
            "content": "This is the content"
        }
    ]
}
```
