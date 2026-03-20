#!/usr/bin/env python3
"""
Streaming Pipeline Design - Performance Benchmarks

Simulates streaming audio pipeline scenarios to compare:
1. Frame format: JSON string vs Python object (serialization overhead)
2. Pipeline throughput: End-to-end latency through N-node chain
3. Pass-through cost: Overhead of frames skipping non-target nodes
4. Cancel propagation: Queue polling vs Event broadcast
5. Async-Thread bridge: asyncio <-> threading communication cost
"""

import time
import queue
import threading
import json
import base64
import dataclasses
import asyncio
import statistics
import sys
import numpy as np
from typing import Any

# ============================================================
# Config
# ============================================================
SAMPLE_RATE = 48000
FRAME_MS = 20
SAMPLES_PER_FRAME = SAMPLE_RATE * FRAME_MS // 1000  # 960
BYTES_PER_FRAME = SAMPLES_PER_FRAME * 2              # 1920 bytes
NUM_NODES = 5
QUEUE_TIMEOUT = 0.5

# ============================================================
# Frame types for proposed approach
# ============================================================
FRAME_AUDIO = 0
FRAME_TEXT = 1
FRAME_CONTROL = 2
FRAME_VIDEO = 3
FRAME_METADATA = 4

@dataclasses.dataclass
class Frame:
    frame_type: int
    timestamp: float
    destination: int    # -2=next node, -1=final output, N=specific node
    data: Any = None
    _extra: dict = dataclasses.field(default_factory=dict)


# ============================================================
# Benchmark 1: Serialization Format
# ============================================================
def bench_serialization(num_frames=2000):
    """
    Compare the per-frame cost of different message formats.
    Simulates creating + reading a single audio frame.
    """
    audio_pcm = np.random.randint(-32768, 32767, SAMPLES_PER_FRAME, dtype=np.int16)
    audio_bytes = audio_pcm.tobytes()

    results = {}

    # --- JSON + base64 (current approach in existing pipeline) ---
    start = time.perf_counter()
    for _ in range(num_frames):
        msg = json.dumps({
            "type": "audio",
            "timestamp": time.time(),
            "destination": -2,
            "audio_data": base64.b64encode(audio_bytes).decode('ascii')
        })
        parsed = json.loads(msg)
        _ = base64.b64decode(parsed["audio_data"])
    results["JSON + base64"] = time.perf_counter() - start

    # --- JSON + list (serialize numpy as list) ---
    start = time.perf_counter()
    for _ in range(num_frames):
        msg = json.dumps({
            "type": "audio",
            "timestamp": time.time(),
            "destination": -2,
            "audio_data": audio_pcm.tolist()
        })
        parsed = json.loads(msg)
        _ = np.array(parsed["audio_data"], dtype=np.int16)
    results["JSON + list"] = time.perf_counter() - start

    # --- Python dict (no serialization) ---
    start = time.perf_counter()
    for _ in range(num_frames):
        msg = {
            "type": FRAME_AUDIO,
            "timestamp": time.time(),
            "destination": -2,
            "data": audio_bytes,
        }
        _ = msg["data"]
    results["Python dict"] = time.perf_counter() - start

    # --- Dataclass ---
    start = time.perf_counter()
    for _ in range(num_frames):
        frame = Frame(FRAME_AUDIO, time.time(), -2, audio_bytes)
        _ = frame.data
    results["Dataclass"] = time.perf_counter() - start

    # --- Dataclass + numpy (zero-copy reference) ---
    start = time.perf_counter()
    for _ in range(num_frames):
        frame = Frame(FRAME_AUDIO, time.time(), -2, audio_pcm)
        _ = frame.data
    results["Dataclass + numpy ref"] = time.perf_counter() - start

    return results


# ============================================================
# Benchmark 2: Pipeline End-to-End Throughput
# ============================================================
def _node_json(input_q, output_q, node_id, stop_event):
    """JSON-based pipeline node (simulates current approach)."""
    while not stop_event.is_set():
        try:
            msg_str = input_q.get(timeout=QUEUE_TIMEOUT)
        except queue.Empty:
            continue
        msg = json.loads(msg_str)
        dest = msg.get("destination", -2)
        if dest != -2 and dest != node_id:
            output_q.put(msg_str)  # pass through
        else:
            msg["destination"] = -2
            output_q.put(json.dumps(msg))


def _node_object(input_q, output_q, node_id, stop_event):
    """Object-based pipeline node (proposed approach)."""
    while not stop_event.is_set():
        try:
            frame = input_q.get(timeout=QUEUE_TIMEOUT)
        except queue.Empty:
            continue
        if frame.destination != -2 and frame.destination != node_id:
            output_q.put(frame)  # pass through
        else:
            frame.destination = -2
            output_q.put(frame)


def bench_pipeline_throughput(num_frames=500):
    """
    Send frames through an N-node pipeline.
    Measures throughput (fps) and per-frame latency.
    """
    audio_bytes = np.random.randint(
        -32768, 32767, SAMPLES_PER_FRAME, dtype=np.int16
    ).tobytes()

    results = {}

    for label, node_fn in [
        ("JSON pipeline", _node_json),
        ("Object pipeline", _node_object),
    ]:
        queues = [queue.Queue() for _ in range(NUM_NODES + 1)]
        stop = threading.Event()
        threads = []
        for i in range(NUM_NODES):
            t = threading.Thread(
                target=node_fn, args=(queues[i], queues[i + 1], i, stop), daemon=True
            )
            t.start()
            threads.append(t)
        time.sleep(0.05)

        latencies = []
        t0 = time.perf_counter()
        for _ in range(num_frames):
            send_t = time.perf_counter()
            if label.startswith("JSON"):
                msg = json.dumps({
                    "type": "audio",
                    "timestamp": time.time(),
                    "destination": -2,
                    "audio_data": base64.b64encode(audio_bytes).decode('ascii'),
                    "_send_t": send_t,
                })
                queues[0].put(msg)
                out = queues[-1].get(timeout=5)
                recv_t = time.perf_counter()
                latencies.append(recv_t - json.loads(out)["_send_t"])
            else:
                frame = Frame(FRAME_AUDIO, time.time(), -2, audio_bytes,
                              {"_send_t": send_t})
                queues[0].put(frame)
                out = queues[-1].get(timeout=5)
                recv_t = time.perf_counter()
                latencies.append(recv_t - out._extra["_send_t"])

        total = time.perf_counter() - t0
        stop.set()
        for t in threads:
            t.join(timeout=2)

        results[label] = {
            "total_s": total,
            "fps": num_frames / total,
            "avg_ms": statistics.mean(latencies) * 1000,
            "p50_ms": statistics.median(latencies) * 1000,
            "p99_ms": sorted(latencies)[int(0.99 * len(latencies))] * 1000,
            "per_node_ms": statistics.mean(latencies) * 1000 / NUM_NODES,
        }
    return results


# ============================================================
# Benchmark 3: Pass-Through Cost
# ============================================================
def bench_passthrough(num_frames=1000):
    """
    Measure the overhead of frames passing through non-target nodes.
    All nodes except the last are non-target (pure pass-through).
    Compare JSON vs object approach.
    """
    audio_bytes = np.random.randint(
        -32768, 32767, SAMPLES_PER_FRAME, dtype=np.int16
    ).tobytes()
    target_node = NUM_NODES - 1  # only the last node processes

    results = {}

    for label, node_fn in [
        ("JSON pass-through", _node_json),
        ("Object pass-through", _node_object),
    ]:
        queues = [queue.Queue() for _ in range(NUM_NODES + 1)]
        stop = threading.Event()
        threads = []
        for i in range(NUM_NODES):
            t = threading.Thread(
                target=node_fn, args=(queues[i], queues[i + 1], i, stop), daemon=True
            )
            t.start()
            threads.append(t)
        time.sleep(0.05)

        latencies = []
        for _ in range(num_frames):
            send_t = time.perf_counter()
            if label.startswith("JSON"):
                msg = json.dumps({
                    "type": "audio",
                    "timestamp": time.time(),
                    "destination": target_node,
                    "audio_data": base64.b64encode(audio_bytes).decode('ascii'),
                    "_send_t": send_t,
                })
                queues[0].put(msg)
                out = queues[-1].get(timeout=5)
                recv_t = time.perf_counter()
                latencies.append(recv_t - json.loads(out)["_send_t"])
            else:
                frame = Frame(FRAME_AUDIO, time.time(), target_node, audio_bytes,
                              {"_send_t": send_t})
                queues[0].put(frame)
                out = queues[-1].get(timeout=5)
                recv_t = time.perf_counter()
                latencies.append(recv_t - out._extra["_send_t"])

        stop.set()
        for t in threads:
            t.join(timeout=2)

        results[label] = {
            "avg_ms": statistics.mean(latencies) * 1000,
            "per_node_ms": statistics.mean(latencies) * 1000 / NUM_NODES,
        }
    return results


# ============================================================
# Benchmark 4: Cancel Propagation
# ============================================================
def bench_cancel(num_trials=200):
    """
    Compare cancel propagation latency:
    - Queue-based: put cancel into N separate queues (current approach)
    - Event-based: set one shared Event (proposed approach)
    """
    results = {}

    # --- Queue-based ---
    def worker_q(cancel_q, ack, stop):
        while not stop.is_set():
            try:
                cancel_q.get(timeout=0.001)
                ack.set()
                return
            except queue.Empty:
                pass

    times_q = []
    for _ in range(num_trials):
        cqs = [queue.Queue() for _ in range(NUM_NODES)]
        acks = [threading.Event() for _ in range(NUM_NODES)]
        stop = threading.Event()
        threads = [
            threading.Thread(target=worker_q, args=(cqs[i], acks[i], stop), daemon=True)
            for i in range(NUM_NODES)
        ]
        for t in threads:
            t.start()
        time.sleep(0.005)

        t0 = time.perf_counter()
        for cq in cqs:
            cq.put("cancel")
        for a in acks:
            a.wait(timeout=1)
        times_q.append((time.perf_counter() - t0) * 1000)

        stop.set()
        for t in threads:
            t.join(timeout=1)

    results["Queue-based (N puts)"] = {
        "avg_ms": statistics.mean(times_q),
        "p99_ms": sorted(times_q)[int(0.99 * len(times_q))],
        "max_ms": max(times_q),
    }

    # --- Event-based ---
    def worker_e(cancel_evt, ack, stop):
        while not stop.is_set():
            if cancel_evt.wait(timeout=0.001):
                ack.set()
                return

    times_e = []
    for _ in range(num_trials):
        cancel_evt = threading.Event()
        acks = [threading.Event() for _ in range(NUM_NODES)]
        stop = threading.Event()
        threads = [
            threading.Thread(
                target=worker_e, args=(cancel_evt, acks[i], stop), daemon=True
            )
            for i in range(NUM_NODES)
        ]
        for t in threads:
            t.start()
        time.sleep(0.005)

        t0 = time.perf_counter()
        cancel_evt.set()
        for a in acks:
            a.wait(timeout=1)
        times_e.append((time.perf_counter() - t0) * 1000)

        stop.set()
        for t in threads:
            t.join(timeout=1)

    results["Event-based (1 set)"] = {
        "avg_ms": statistics.mean(times_e),
        "p99_ms": sorted(times_e)[int(0.99 * len(times_e))],
        "max_ms": max(times_e),
    }

    return results


# ============================================================
# Benchmark 5: Async ↔ Thread Bridge
# ============================================================
def bench_async_bridge(num_frames=500):
    """
    Simulate WebRTC (async) → Queue → Pipeline (thread) → Queue → WebRTC (async).
    Measure the round-trip overhead of crossing the async/thread boundary.
    """
    audio_bytes = np.random.randint(
        -32768, 32767, SAMPLES_PER_FRAME, dtype=np.int16
    ).tobytes()

    def sync_worker(in_q, out_q, stop):
        """Simulates a single threaded pipeline node."""
        while not stop.is_set():
            try:
                frame = in_q.get(timeout=QUEUE_TIMEOUT)
                out_q.put(frame)
            except queue.Empty:
                continue

    async def run_test():
        in_q = queue.Queue()
        out_q = queue.Queue()
        stop = threading.Event()

        t = threading.Thread(target=sync_worker, args=(in_q, out_q, stop), daemon=True)
        t.start()

        loop = asyncio.get_event_loop()
        latencies = []

        for _ in range(num_frames):
            send_t = time.perf_counter()
            frame = Frame(FRAME_AUDIO, send_t, -2, audio_bytes)
            # async → thread queue
            await loop.run_in_executor(None, in_q.put, frame)
            # thread queue → async
            result = await loop.run_in_executor(None, out_q.get, True, 5.0)
            latencies.append(time.perf_counter() - result.timestamp)

        stop.set()
        t.join(timeout=2)
        return latencies

    latencies = asyncio.run(run_test())
    return {
        "Async→Thread→Async": {
            "avg_ms": statistics.mean(latencies) * 1000,
            "p50_ms": statistics.median(latencies) * 1000,
            "p99_ms": sorted(latencies)[int(0.99 * len(latencies))] * 1000,
            "fps": num_frames / sum(latencies),
        }
    }


# ============================================================
# Benchmark 6: Queue mechanism comparison
# ============================================================
def bench_queue_types(num_ops=10000):
    """
    Compare raw throughput of different queue/channel mechanisms
    for passing Frame objects between threads.
    """
    audio_bytes = b'\x00' * BYTES_PER_FRAME
    results = {}

    # --- threading.Queue ---
    q = queue.Queue()
    t0 = time.perf_counter()
    for _ in range(num_ops):
        q.put_nowait(Frame(FRAME_AUDIO, 0.0, -2, audio_bytes))
        q.get_nowait()
    results["threading.Queue"] = time.perf_counter() - t0

    # --- queue.SimpleQueue (no task_done/join overhead) ---
    sq = queue.SimpleQueue()
    t0 = time.perf_counter()
    for _ in range(num_ops):
        sq.put(Frame(FRAME_AUDIO, 0.0, -2, audio_bytes))
        sq.get()
    results["queue.SimpleQueue"] = time.perf_counter() - t0

    # --- collections.deque (no locking, single-thread only) ---
    from collections import deque
    dq = deque()
    t0 = time.perf_counter()
    for _ in range(num_ops):
        dq.append(Frame(FRAME_AUDIO, 0.0, -2, audio_bytes))
        dq.popleft()
    results["collections.deque"] = time.perf_counter() - t0

    return results


# ============================================================
# Main
# ============================================================
def print_header(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def main():
    print("Streaming Pipeline Design - Performance Benchmarks")
    print(f"Python {sys.version.split()[0]}")
    print(f"Audio: {SAMPLE_RATE}Hz, {FRAME_MS}ms/frame, "
          f"{SAMPLES_PER_FRAME} samples, {BYTES_PER_FRAME} bytes")
    print(f"Pipeline: {NUM_NODES} nodes")

    # --- Bench 1 ---
    print_header("1. Serialization Format (2000 frames)")
    r = bench_serialization(2000)
    baseline = r["JSON + base64"]
    for name, elapsed in sorted(r.items(), key=lambda x: x[1]):
        per = elapsed / 2000 * 1_000_000
        speedup = baseline / elapsed
        print(f"  {name:25s}  {per:8.1f} μs/frame  {speedup:6.1f}x vs JSON")

    # --- Bench 2 ---
    print_header("2. Pipeline End-to-End (500 frames × 5 nodes)")
    r = bench_pipeline_throughput(500)
    for name, d in r.items():
        print(f"  {name}:")
        print(f"    Throughput:   {d['fps']:>8.0f} fps")
        print(f"    Avg latency:  {d['avg_ms']:>8.3f} ms")
        print(f"    P50 latency:  {d['p50_ms']:>8.3f} ms")
        print(f"    P99 latency:  {d['p99_ms']:>8.3f} ms")
        print(f"    Per-node avg: {d['per_node_ms']:>8.3f} ms")

    # --- Bench 3 ---
    print_header("3. Pass-Through Cost (1000 frames, target=last node)")
    r = bench_passthrough(1000)
    for name, d in r.items():
        print(f"  {name}:")
        print(f"    Avg total:    {d['avg_ms']:>8.3f} ms")
        print(f"    Per-node avg: {d['per_node_ms']:>8.3f} ms")

    # --- Bench 4 ---
    print_header("4. Cancel Propagation (200 trials, 5 nodes)")
    r = bench_cancel(200)
    for name, d in r.items():
        print(f"  {name}:")
        print(f"    Avg: {d['avg_ms']:>6.3f} ms  P99: {d['p99_ms']:>6.3f} ms  "
              f"Max: {d['max_ms']:>6.3f} ms")

    # --- Bench 5 ---
    print_header("5. Async ↔ Thread Bridge (500 round-trips)")
    r = bench_async_bridge(500)
    for name, d in r.items():
        print(f"  {name}:")
        print(f"    Avg: {d['avg_ms']:.3f} ms  P50: {d['p50_ms']:.3f} ms  "
              f"P99: {d['p99_ms']:.3f} ms  ({d['fps']:.0f} fps)")

    # --- Bench 6 ---
    print_header("6. Queue Mechanism (10000 put+get ops)")
    r = bench_queue_types(10000)
    for name, elapsed in sorted(r.items(), key=lambda x: x[1]):
        per = elapsed / 10000 * 1_000_000
        print(f"  {name:25s}  {per:6.2f} μs/op  ({10000/elapsed:.0f} ops/s)")

    print(f"\n{'='*60}")
    print("  Done")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
