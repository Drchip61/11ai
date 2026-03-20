# Multimodal Streaming Pipeline Design Analysis

## 1. Requirements

### 1.1 Input

Client sends multimodal streaming data to server:

| Type | Nature | Rate | Example |
|------|--------|------|---------|
| Audio | Continuous stream | 50 fps (20ms/frame, 48kHz) | Mic capture |
| Video | Continuous stream | 25-30 fps | Camera |
| Text | Discrete | Event-driven | User typed message |
| Control | Discrete | Event-driven | Interrupt, toggle, mode switch |

Some frames carry auxiliary information: a user pressing a button (control), a text input overlaid on the audio stream, multimodal triggers attached to specific moments.

### 1.2 Output

Server sends multimodal streaming data back to client:

| Type | Nature | Rate | Example |
|------|--------|------|---------|
| Audio | Continuous stream | 50 fps | TTS synthesized speech |
| Video | Continuous stream | 25-30 fps | Avatar animation frames |
| Motion | Continuous/semi-continuous | Per-frame or per-segment | Quaternion rotation, blend shapes |
| Tags | Discrete | Per-segment | Emotion label, action type |
| Text | Discrete | Per-segment | Response text, subtitle |

Output must be **continuous** — even when the pipeline has no content to send, the output must produce idle state (silence + idle animation).

### 1.3 Processing Pipeline

```
Audio ──→ VAD ──→ ASR ──→ LLM (streaming) ──→ TTS ──→ Audio out
Video ──→ (optional) ─────────────────────────→ Motion ──→ Video out
                                              → Tags ──→ DataChannel out
```

Each stage has different input/output rate and granularity:

| Stage | Input | Output | Rate change |
|-------|-------|--------|-------------|
| VAD | Audio frames (50fps) | Speech segments (variable) | Aggregate |
| ASR | Speech segment | Text | Aggregate |
| LLM | Text | Token stream | Disaggregate |
| TTS | Text sentence | Audio frames | Disaggregate |
| Motion | Tags/text | Rotation/blend data | Transform |

### 1.4 Control Requirements

- **Interruption**: User speaks while system is responding → cancel current generation, start processing new input
- **Full-duplex**: Input and output run simultaneously and independently
- **Low latency**: End-to-end from user speech end to first response audio < 500ms (excluding model inference time)
- **Graceful degradation**: Slow stages should not stall the pipeline; buffer management prevents OOM

### 1.5 Flexibility

- **DAG support**: Branching (one stage outputs to multiple downstream) and merging (one stage receives from multiple upstream), linearized into a sequential chain (same as current architecture)
- **Configurable**: Pipeline topology defined in config file, modules are pluggable
- **Multimodal routing**: Different data types can be routed to different nodes within the same linear chain

---

## 2. Transport Layer

### 2.1 Why WebRTC

The transport layer must support:

1. **Bidirectional real-time media** (audio, video)
2. **Low latency over lossy networks** (UDP preferred over TCP)
3. **Echo cancellation** (full-duplex: system speaking while user speaks)
4. **Side channel for structured data** (text, control, metadata)

| Capability | WebSocket | WebRTC |
|-----------|-----------|--------|
| Protocol | TCP | UDP (media), SCTP (data) |
| Packet loss handling | Retransmit (adds latency) | Drop & continue |
| Echo cancellation | Manual (application layer) | Built-in (browser-native AEC) |
| Codec negotiation | Manual | Automatic (Opus, VP8/H264) |
| Jitter buffer | Manual | Built-in |
| Data channel | The connection itself | DataChannel (configurable reliable/unreliable) |
| Browser support | Native | Native (getUserMedia + RTCPeerConnection) |

**Conclusion**: WebRTC is the correct choice. WebSocket cannot provide echo cancellation at the transport level, and TCP's head-of-line blocking makes it unsuitable for real-time media under imperfect network conditions.

### 2.2 Data Channel Mapping

One RTCPeerConnection carries everything:

```
RTCPeerConnection
├── Audio Track (sendrecv)     ← Mic input / TTS output
├── Video Track (sendrecv)     ← Camera input / Avatar output
└── DataChannel (bidirectional)
    ├── → Server: text input, control signals, mode switches
    └── ← Client: motion data, tags, text responses, metadata
```

**DataChannel** is configured with:
- `ordered: true` for control messages and text (must arrive in order)
- Motion/rotation data can use a separate DataChannel with `ordered: false, maxRetransmits: 0` for lowest latency if needed

DataChannel messages use a simple type-tagged JSON format:

```json
// Client → Server
{"type": "text", "content": "hello"}
{"type": "control", "action": "interrupt"}
{"type": "control", "action": "toggle", "key": "mute", "value": true}

// Server → Client
{"type": "motion", "rotation": [0.1, 0.2, 0.3, 0.4], "blendshapes": {...}}
{"type": "tag", "emotion": "happy", "action": "wave"}
{"type": "text", "content": "response text", "segment_id": 3}
```

### 2.3 Signaling

WebRTC requires a signaling server for SDP exchange and ICE candidate negotiation. This uses standard HTTP endpoints on the existing FastAPI server:

```
POST /rtc/offer       ← Client sends SDP offer
POST /rtc/candidate   ← ICE candidate exchange
POST /rtc/hangup      ← Client disconnects
```

The signaling endpoints share the same management API (register, init_pipeline, etc.) with the WebSocket-based pipeline. A client chooses its connection mode at init time.

---

## 3. Frame Format & Inter-Node Communication

### 3.1 Current Approach Analysis

The current pipeline passes JSON strings through `threading.Queue`:

```python
# Current: each message is a JSON string
msg = json.dumps({"type": "audio", "audio_data": base64.b64encode(pcm).decode(), ...})
queue.put(msg)
# ...
received = queue.get()
data = json.loads(received)
audio = base64.b64decode(data["audio_data"])
```

### 3.2 Benchmark Results

Testing with 48kHz 16-bit mono audio, 20ms frames (1920 bytes/frame):

**Serialization overhead per frame:**

| Format | μs/frame | vs JSON |
|--------|----------|---------|
| Python dict (no serialize) | 0.1 | 129.7x |
| Dataclass + numpy ref | 0.1 | 69.5x |
| Dataclass | 0.1 | 69.2x |
| JSON + base64 | 10.2 | 1.0x |
| JSON + list | 73.6 | 0.1x |

**Pipeline throughput (5-node chain, 500 frames):**

| Approach | FPS | Avg latency | Per-node |
|----------|-----|-------------|----------|
| Object pipeline | 45,307 | 0.022 ms | 0.004 ms |
| JSON pipeline | 11,604 | 0.082 ms | 0.016 ms |

**Queue mechanism (10,000 put+get operations):**

| Queue type | μs/op | Ops/s |
|------------|-------|-------|
| collections.deque | 0.13 | 7.7M |
| queue.SimpleQueue | 0.14 | 7.3M |
| threading.Queue | 0.74 | 1.4M |

> Benchmark code: [benchmarks/benchmark_all.py](benchmarks/benchmark_all.py)

### 3.3 Key Insight

Even the JSON pipeline (11,604 fps) far exceeds the 50fps audio requirement. **Pipeline transport is not the bottleneck.** The real latency comes from processing inside nodes (ASR ~200ms, LLM ~1s, TTS ~200ms) and network calls to external services.

However, the serialization overhead is **unnecessary waste**. Nodes run in the same process — there is no reason to serialize to JSON and back for every frame. Using Python objects directly is 4x faster at the pipeline level with zero additional complexity.

### 3.4 Recommended Frame Format

```python
@dataclasses.dataclass
class Frame:
    frame_type: int       # AUDIO=0, TEXT=1, CONTROL=2, VIDEO=3, METADATA=4
    timestamp: float      # From client or time.time() fallback
    destination: int      # -2=next, -1=final, N=specific node
    data: Any = None      # PCM bytes, text string, control dict, etc.
    _extra: dict = field(default_factory=dict)  # Pass-through vars
```

Inter-node communication: **`queue.SimpleQueue`** — thread-safe, 5x faster than `threading.Queue`, no task_done/join overhead (which is unused anyway).

---

## 4. Pipeline Architecture

### 4.1 Linear Topology (Preserved)

The current DAG linearization approach works equally well for streaming. The proof and mechanism are unchanged:

1. Topological sort ensures every node connects to higher-numbered nodes
2. Frames carry a `destination` field indicating the target node
3. Non-target nodes check `destination` and pass through immediately

This preserves linear simplicity while supporting arbitrary DAG structures.

**Pass-through cost is negligible** (benchmark result: 0.005ms per node for objects).

### 4.2 Typed Frame Routing

In addition to destination-based routing (which node), frames are typed (what kind of data). This enables nodes to handle different stream types differently:

```python
def process(self, frame: Frame):
    if frame.frame_type == FRAME_AUDIO:
        self.buffer_audio(frame)       # Accumulate for ASR
    elif frame.frame_type == FRAME_TEXT:
        self.process_text(frame)       # Feed to LLM
    elif frame.frame_type == FRAME_CONTROL:
        self.handle_control(frame)     # Interrupt, toggle, etc.
    else:
        self.forward(frame)            # Pass through unknown types
```

This is a natural extension of the current destination check. The per-frame cost is one integer comparison.

### 4.3 Node Processing Models

Different nodes have fundamentally different processing patterns:

| Pattern | Example | Input | Output | Behavior |
|---------|---------|-------|--------|----------|
| Aggregate | VAD, ASR | Stream of frames | Discrete events | Buffer N frames, output when condition met |
| Transform | LLM | Discrete event | Stream of tokens | One input → many outputs (streaming) |
| Disaggregate | TTS | Text sentence | Audio frames | One input → many output frames |
| Pass-through | DataQuery | Discrete | Discrete | 1:1 transform |
| Continuous | Animation | Tags + state | Frame stream | Continuous output regardless of input |

The base node class must support all these patterns. The key difference from the current `BaseProcessingStep`:

**Current**: `process(data)` → called once per message, returns once, produces output via `output_to_queue()`.

**Proposed**: The node's main loop decides when to read, when to process, and when to output. The framework provides the input queue and output queue; the node manages its own timing.

```python
class StreamingNode:
    def run(self):
        """Main loop — node controls its own read/process/write timing."""
        while not self.stop_event.is_set():
            # Node decides: read from queue? Process buffer? Write output?
            self.step()

    def step(self):
        """Override this. Called in the main loop."""
        raise NotImplementedError
```

Example: VAD node

```python
class VADNode(StreamingNode):
    def custom_init(self):
        self.audio_buffer = []
        self.is_speech = False

    def step(self):
        frame = self.try_get(timeout=0.01)  # Non-blocking-ish read
        if frame is None:
            return

        if frame.frame_type != FRAME_AUDIO:
            self.forward(frame)  # Pass through non-audio frames
            return

        self.audio_buffer.append(frame.data)
        speech_detected = self.detect_speech(self.audio_buffer)

        if speech_detected and not self.is_speech:
            self.is_speech = True
            # Output accumulated speech start
            self.output(Frame(FRAME_CONTROL, frame.timestamp, -2, {"signal": "speech_start"}))

        if self.is_speech:
            self.output(frame)  # Forward audio frames during speech

        if not speech_detected and self.is_speech:
            self.is_speech = False
            self.output(Frame(FRAME_CONTROL, frame.timestamp, -2, {"signal": "speech_end"}))
            self.audio_buffer.clear()
```

### 4.4 Node Lifecycle

```
init → run loop → [cancel] → drain → cleanup
                     ↑
              stop_event.set()
```

- **init**: Called once, set up buffers, load models, connect to services
- **run loop**: Continuous `step()` calls
- **cancel**: Receives cancel signal, clears buffers, resets state
- **drain**: Flushes remaining output (or discards if canceled)
- **cleanup**: Release resources

---

## 5. Entry & Exit

### 5.1 Entry: WebRTC → Pipeline

The entry node is an **async** component that bridges WebRTC (asyncio) and the pipeline (threaded):

```
WebRTC PeerConnection
  ├── on_track(audio) ──→ decode PCM ──→ Frame(AUDIO) ──→ pipeline input queue
  ├── on_track(video) ──→ decode ──→ Frame(VIDEO) ──→ pipeline input queue
  └── on_datachannel_message ──→ parse ──→ Frame(TEXT|CONTROL) ──→ pipeline input queue
```

Implementation sketch:

```python
class PipelineEntry:
    """Bridges WebRTC input to pipeline input queue."""

    def __init__(self, input_queue: SimpleQueue):
        self.input_queue = input_queue

    def on_audio_track(self, track):
        """Called when client's audio track is received."""
        asyncio.create_task(self._read_audio(track))

    async def _read_audio(self, track):
        while True:
            frame = await track.recv()  # aiortc MediaStreamTrack
            pcm = frame.to_ndarray()    # Decode to numpy
            self.input_queue.put(Frame(
                frame_type=FRAME_AUDIO,
                timestamp=time.time(),
                destination=-2,
                data=pcm
            ))

    def on_datachannel_message(self, message):
        """Called when DataChannel message is received."""
        data = json.loads(message)
        if data["type"] == "text":
            self.input_queue.put(Frame(FRAME_TEXT, time.time(), -2, data["content"]))
        elif data["type"] == "control":
            self.input_queue.put(Frame(FRAME_CONTROL, time.time(), -2, data))
```

### 5.2 Exit: Pipeline → WebRTC

The exit node is also async, taking frames from the pipeline output queue and feeding them to WebRTC tracks:

```
pipeline output queue ──→ Frame(AUDIO) ──→ encode ──→ Audio Track
                      ──→ Frame(VIDEO) ──→ encode ──→ Video Track
                      ──→ Frame(METADATA|TEXT|TAG) ──→ serialize ──→ DataChannel
```

Key challenge: **audio and video tracks must output continuously at fixed rate.** The exit node cannot just "wait for the next frame" — if there's no content, it must output silence/idle.

```python
class PipelineExit:
    """Bridges pipeline output queue to WebRTC output."""

    def __init__(self, output_queue: SimpleQueue):
        self.output_queue = output_queue
        self.audio_buffer = collections.deque()
        self.video_state = "idle"
        self.pending_metadata = []

    def drain_queue(self):
        """Move all available frames from queue to typed buffers."""
        while True:
            try:
                frame = self.output_queue.get_nowait()
            except Empty:
                break
            if frame.frame_type == FRAME_AUDIO:
                self.audio_buffer.append(frame.data)
            elif frame.frame_type == FRAME_VIDEO:
                # Update video state
                pass
            elif frame.frame_type in (FRAME_METADATA, FRAME_TEXT):
                self.pending_metadata.append(frame)

    async def emit_audio(self) -> np.ndarray:
        """Called by AudioTrack at 50fps. Must always return data."""
        self.drain_queue()
        if self.audio_buffer:
            return self.audio_buffer.popleft()
        else:
            return np.zeros(SAMPLES_PER_FRAME, dtype=np.int16)  # Silence

    async def emit_video(self) -> np.ndarray:
        """Called by VideoTrack at 25fps. Must always return a frame."""
        self.drain_queue()
        return self.state_machine.step_frame()  # Idle or active animation

    def flush_metadata(self, datachannel):
        """Send pending metadata through DataChannel."""
        for frame in self.pending_metadata:
            datachannel.send(json.dumps(frame.data))
        self.pending_metadata.clear()
```

### 5.3 Async ↔ Thread Bridge

The entry is async (WebRTC callbacks), the pipeline is threaded (node loops). The bridge is a `queue.SimpleQueue`:
- Entry (async) → `queue.put()` → Pipeline (thread)
- Pipeline (thread) → `queue.put()` → Exit (async polls)

Benchmark result: **0.034ms round-trip** for Async→Thread→Async. At 50fps (20ms/frame), this is 0.17% of the frame budget. Negligible.

No special bridging mechanism is needed. `SimpleQueue` works directly from both async and threaded contexts.

---

## 6. Interruption

### 6.1 The Streaming Interruption Problem

When the user interrupts (speaks while system is responding), the system must:

1. **Immediately** stop current output (no stale audio leaking out)
2. **Cancel** in-progress processing in all nodes (LLM generation, TTS synthesis)
3. **Clear** buffered data in all nodes and queues
4. **Start** processing the new input

This is more complex than the current message-based cancel because:
- Multiple nodes are actively processing simultaneously (LLM streaming tokens while TTS is synthesizing)
- Buffers at each node contain partial data that must be discarded
- The output node has buffered audio frames that haven't been sent yet

### 6.2 Benchmark: Cancel Propagation

| Mechanism | Avg | P99 | Max |
|-----------|-----|-----|-----|
| Queue-based (N separate puts) | 0.079 ms | 0.122 ms | 0.157 ms |
| Event-based (1 broadcast set) | 0.073 ms | 0.101 ms | 0.105 ms |

Both are sub-millisecond. Event is slightly faster and more consistent. More importantly, Event is architecturally cleaner for broadcast — one `set()` operation notifies all nodes.

> Benchmark code: [benchmarks/benchmark_all.py](benchmarks/benchmark_all.py), Benchmark 4

### 6.3 Proposed Mechanism

Use a **two-level cancel**:

**Level 1: Immediate stop (Event)**
- A shared `threading.Event` (`cancel_event`) is visible to all nodes
- When interrupt detected (VAD sees new speech, or explicit cancel signal from client), `cancel_event.set()`
- Every node checks `cancel_event` at the top of its `step()` loop
- On cancel: clear internal buffers, reset state, wait for new data
- The exit node immediately switches to silence/idle output

**Level 2: Timestamp-based ordering (same as current)**
- Cancel carries a timestamp. Frames with timestamp <= cancel_timestamp are discarded
- This handles the case where old frames are still in transit in queues
- Preserves the proven mechanism from the current pipeline

```python
class StreamingNode:
    def run(self):
        while not self.stop_event.is_set():
            # Check cancel
            if self.cancel_event.is_set():
                self.handle_cancel()
                self.cancel_event.clear()  # Per-node clear, or use a counter
                continue
            self.step()

    def handle_cancel(self):
        """Clear buffers and reset state."""
        # Drain input queue (discard old frames)
        while not self.input_queue.empty():
            try:
                self.input_queue.get_nowait()
            except Empty:
                break
        self.cancel_timestamp = time.time()
        self.custom_cancel()  # Node-specific cleanup
```

**Important**: The cancel_event needs to be per-pipeline, not per-node. All nodes in one pipeline share the same event. After all nodes have acknowledged the cancel, the event is cleared and new frames flow.

A practical implementation uses an `Event` + atomic `cancel_timestamp`:

```python
# On interrupt:
pipeline.cancel_timestamp = current_time
pipeline.cancel_event.set()

# Each node:
if self.cancel_event.is_set():
    self.clear_buffers()
    self.local_cancel_ts = pipeline.cancel_timestamp
    # Continue running, but discard any frame with ts <= local_cancel_ts
```

This avoids the need to synchronize "all nodes have acknowledged" — each node independently starts discarding old frames and processing new ones.

### 6.4 Exit Node Behavior on Cancel

The exit node is special because it must **immediately** stop sending old audio:

1. `cancel_event` is set
2. Exit node clears `audio_buffer`
3. Next `emit_audio()` call returns silence
4. Client hears silence immediately (next 20ms frame)

Latency from interrupt to silence: **one audio frame period (20ms)** in the worst case.

---

## 7. Current Module Overhead Analysis

### 7.1 What the Current BaseProcessingStep Does Per Message

```python
# For each message, the current node:
1. queue.get()                     # Wait for message (threading.Queue)
2. json.loads(data)                # Deserialize
3. Check destination (skip?)       # Route
4. Check signal (catch/forward?)   # Signal handling
5. Check cancel_timestamp          # Cancel check
6. extract_input_data()            # Parse input vars from dict
7. extract_pass_data()             # Parse pass-through vars
8. process()                       # Actual work (subclass)
9. output_to_queue()               # Serialize + put to next queue
   - Build output dict
   - Add pass-through vars
   - Add timestamp
   - json.dumps()
   - queue.put()
```

Steps 2, 6, 7, 9 involve JSON parsing and dict manipulation. For the streaming case, most of this is unnecessary overhead:
- **JSON serialization**: 10.2 μs/frame (benchmark 1), completely avoidable
- **Var extraction**: Dict lookups into a flat JSON structure. With typed Frame objects, data is already in the right field
- **threading.Queue**: 0.74 μs/op vs SimpleQueue 0.14 μs/op

### 7.2 What the Streaming Node Needs Per Frame

```python
1. input_queue.get()               # SimpleQueue: 0.14 μs
2. Check frame_type (int compare)  # <0.01 μs
3. Check destination (int compare) # <0.01 μs
4. Check cancel_event              # Event.is_set(): <0.01 μs
5. step() logic                    # Node-specific
6. output_queue.put(frame)         # SimpleQueue: 0.14 μs
```

Total overhead per frame (excluding actual processing): **~0.3 μs** vs current **~15 μs**.

This is a 50x reduction, but as noted, even the current overhead is not the bottleneck at 50fps. The real benefit is **architectural simplicity** — Frame objects are cleaner to work with than JSON dicts with string keys.

---

## 8. Complete Solution

### 8.1 Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                     FastAPI Server                               │
│  ┌──────────┐  ┌──────────────┐  ┌──────────────────────────┐  │
│  │ HTTP API │  │ WebSocket    │  │ WebRTC Signaling         │  │
│  │ register │  │ Message Mode │  │ /rtc/offer, /rtc/candidate│  │
│  │ init     │  │ (existing)   │  │                          │  │
│  │ config   │  │              │  │                          │  │
│  └──────────┘  └──────┬───────┘  └────────────┬─────────────┘  │
│                       │                        │                │
│              ┌────────▼────────┐    ┌──────────▼──────────┐    │
│              │ Message Pipeline│    │ RTCPeerConnection    │    │
│              │ (current, queue │    │ ├─ Audio Track (I/O) │    │
│              │  + JSON msgs)   │    │ ├─ Video Track (I/O) │    │
│              └─────────────────┘    │ └─ DataChannel (I/O) │    │
│                                     └──────────┬──────────┘    │
│                                                │               │
│                                     ┌──────────▼──────────┐    │
│                                     │ Pipeline Entry      │    │
│                                     │ (demux → frames)    │    │
│                                     └──────────┬──────────┘    │
│                                                │               │
│                                     ┌──────────▼──────────┐    │
│                                     │ Streaming Pipeline   │    │
│                                     │ Node₁→Node₂→...→Nodeₙ   │
│                                     │ (SimpleQueue + Frame)│    │
│                                     └──────────┬──────────┘    │
│                                                │               │
│                                     ┌──────────▼──────────┐    │
│                                     │ Pipeline Exit       │    │
│                                     │ (frames → mux)      │    │
│                                     └─────────────────────┘    │
└─────────────────────────────────────────────────────────────────┘
```

Two pipeline modes coexist:
- **Message mode** (WebSocket): Current pipeline, for request-response use cases
- **Streaming mode** (WebRTC): New pipeline, for real-time conversation

They share: management API, config system, external services (ASR, LLM, TTS).

### 8.2 Key Interface Definitions

```python
# ─── Frame ───
FRAME_AUDIO    = 0
FRAME_TEXT     = 1
FRAME_CONTROL  = 2
FRAME_VIDEO    = 3
FRAME_METADATA = 4

@dataclasses.dataclass
class Frame:
    frame_type: int
    timestamp: float
    destination: int      # -2=next, -1=final, N=specific node
    data: Any = None
    _extra: dict = field(default_factory=dict)


# ─── Base Streaming Node ───
class StreamingNode:
    def __init__(self, node_id, input_queue, output_queue,
                 cancel_event, stop_event, config):
        self.node_id = node_id
        self.input_queue = input_queue      # queue.SimpleQueue
        self.output_queue = output_queue    # queue.SimpleQueue
        self.cancel_event = cancel_event    # threading.Event (shared)
        self.stop_event = stop_event        # threading.Event (shared)
        self.cancel_timestamp = 0
        self.config = config
        self.custom_init()

    def custom_init(self):
        """Override: node-specific initialization."""
        pass

    def run(self):
        """Main loop. Runs in its own thread."""
        while not self.stop_event.is_set():
            if self.cancel_event.is_set():
                self._handle_cancel()
                continue
            self.step()
        self.custom_cleanup()

    def step(self):
        """Override: one iteration of the node's work."""
        raise NotImplementedError

    def try_get(self, timeout=0.01):
        """Non-blocking read from input queue."""
        try:
            frame = self.input_queue.get(timeout=timeout)
            if frame.timestamp <= self.cancel_timestamp:
                return None  # Discard stale frame
            return frame
        except:
            return None

    def forward(self, frame):
        """Pass frame through without processing."""
        self.output_queue.put(frame)

    def output(self, frame):
        """Send a new frame to the next node."""
        self.output_queue.put(frame)

    def _handle_cancel(self):
        """Clear buffers on cancel."""
        while True:
            try:
                self.input_queue.get_nowait()
            except:
                break
        self.cancel_timestamp = time.time()
        self.custom_cancel()

    def custom_cancel(self):
        """Override: node-specific cancel cleanup."""
        pass

    def custom_cleanup(self):
        """Override: cleanup on shutdown."""
        pass
```

### 8.3 Example Pipeline Config

```json
{
    "mode": "streaming",
    "pipeline": [
        {
            "node_id": 1,
            "function": "streaming_vad",
            "config": {
                "frame_types": ["audio"],
                "vad_threshold": 0.5,
                "min_speech_ms": 250,
                "min_silence_ms": 500
            }
        },
        {
            "node_id": 2,
            "function": "streaming_asr",
            "config": {
                "frame_types": ["audio"],
                "model": "sensevoice",
                "pass_through": ["text", "control"]
            }
        },
        {
            "node_id": 3,
            "function": "streaming_llm",
            "config": {
                "frame_types": ["text"],
                "model": "qwen",
                "punctuations": "、：，。？！:,.?!\n",
                "sentence_threshold": 5,
                "next_nodes": [4, 5]
            }
        },
        {
            "node_id": 4,
            "function": "streaming_motion",
            "config": {
                "frame_types": ["metadata"],
                "dataset": "amiya_motion"
            }
        },
        {
            "node_id": 5,
            "function": "streaming_tts",
            "config": {
                "frame_types": ["text"],
                "voice": "amiya",
                "sample_rate": 48000
            }
        }
    ]
}
```

### 8.4 Example: Full Data Flow

User says "Hello" while system is idle:

```
Time  Entry                Pipeline                          Exit
──────────────────────────────────────────────────────────────────────
0ms   Audio frames ─→      VAD: buffering...                  Silence + Idle
20ms  Audio frames ─→      VAD: buffering...                  Silence + Idle
...
300ms Audio frames ─→      VAD: speech detected! ──→          Silence + Idle
                           ASR: accumulating frames...
600ms (silence)            ASR: "Hello" ──→                   Silence + Idle
                           LLM: generating...
650ms                      LLM: "你好" ──→ TTS                Silence + Idle
                           LLM: "[wave]" ──→ Motion
700ms                      Motion: rotation data ──→          DataChannel: motion
800ms                      TTS: audio frames ──→              Audio: TTS speech
                                                              Video: Active anim
1200ms                     LLM: "很高兴见到你" ──→ TTS          Audio: TTS speech
1500ms                     TTS: audio frames ──→              Audio: TTS speech
1800ms                     LLM: EoS                           Audio: Silence
                                                              Video: Idle anim
```

User interrupts at 1000ms (speaks while system is responding):

```
Time  Entry                Pipeline                          Exit
──────────────────────────────────────────────────────────────────────
1000ms VAD: new speech! ──→ cancel_event.set()                Immediately:
                           LLM: stops generation              - Clear audio buffer
                           TTS: clears buffer                 - Output silence
                           All: discard old frames            - Switch to idle
1020ms Audio frames ─→     VAD: buffering new speech...       Silence + Idle
...
```

### 8.5 What Stays the Same

- Management API (register, init_pipeline, config, etc.)
- Config file format (extended with `"mode": "streaming"`)
- Linear DAG topology and destination-based routing logic
- External services (ASR, LLM, TTS as separate processes)
- Thread-per-node execution model

### 8.6 What Changes

| Aspect | Current (Message Mode) | New (Streaming Mode) |
|--------|----------------------|---------------------|
| Transport | WebSocket | WebRTC |
| Message format | JSON string | Frame dataclass |
| Queue type | threading.Queue | queue.SimpleQueue |
| Node interface | `process(data)` called per message | `step()` called in loop, node controls timing |
| Cancel | cancel_queue per node | Shared Event + timestamp |
| Entry | WebSocket receive → JSON → queue | WebRTC track callbacks → Frame → queue |
| Exit | Queue → JSON → WebSocket send | Queue → Frame → WebRTC track / DataChannel |
| Output timing | Send when ready | Continuous (silence/idle when no content) |

### 8.7 Implementation Path

1. **Define Frame + StreamingNode base class** — The foundation. Test independently.
2. **Implement Pipeline Entry/Exit** — Bridge WebRTC to/from SimpleQueue. Test with a passthrough pipeline.
3. **Implement VAD node** — First real streaming node. Test with audio file input.
4. **Port ASR/LLM/TTS nodes** — Adapt current modules to StreamingNode interface. Each is a thin wrapper that calls the same external service.
5. **Implement cancel mechanism** — Event + timestamp. Test with simulated interrupt.
6. **Integration** — Connect everything. Test end-to-end with a WebRTC client.

Each step is independently testable. The streaming pipeline can be developed alongside the existing message pipeline without breaking it.
