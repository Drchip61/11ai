"""Simulate 30 typical user questions and print the reply + TTS segment for each."""
from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient
from mio_server.main import create_app

QUESTIONS = [
    "你好呀",
    "你是谁？",
    "今天天气怎么样",
    "我好累啊",
    "给我讲个笑话吧",
    "我今天面试了，好紧张",
    "你喜欢什么颜色？",
    "帮我想个晚饭吃什么",
    "我失眠了怎么办",
    "你会唱歌吗",
    "我刚刚跟朋友吵架了",
    "推荐一部好看的动漫",
    "我是程序员，每天都加班",
    "你觉得AI会取代人类吗",
    "我喜欢吃火锅",
    "最近压力好大",
    "周末有什么好玩的推荐吗",
    "我养了一只猫，叫小橘",
    "你能记住我说的话吗",
    "我讨厌下雨天",
    "帮我查一下最新的AI新闻",
    "我考试通过了！",
    "你有什么特长",
    "我想学日语，难不难",
    "晚安",
    "我觉得远程办公更高效",
    "你会生气吗",
    "我今天被表扬了，好开心",
    "给我一些减压的建议",
    "谢谢你陪我聊天",
]

def main():
    app = create_app(database_path=":memory:", start_scheduler=False)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/mio/sessions",
            json={"user_id": "u_sim", "timezone": "Asia/Shanghai", "locale": "zh-CN", "capabilities": {"tts": True}},
        )
        session_id = resp.json()["session_id"]

        for i, question in enumerate(QUESTIONS, 1):
            resp = client.post(
                f"/v1/mio/sessions/{session_id}/messages",
                json={"user_id": "u_sim", "input": {"type": "text", "text": question}},
            )
            turn_id = resp.json()["turn_id"]

            deadline = time.monotonic() + 10
            while True:
                turn = client.app.state.mio.repository.get_turn(turn_id)
                if turn and turn.get("completed_at"):
                    break
                if time.monotonic() > deadline:
                    print(f"[{i:02d}] TIMEOUT: {question}")
                    break
                time.sleep(0.02)

            events = client.app.state.mio.event_bus.replay_since(session_id, 0)
            tts_segs = [e.data for e in events if e.event == "mio.tts.segment" and e.data.get("turn_id") == turn_id]
            deltas = [e.data["delta"] for e in events if e.event == "response.output_text.delta" and e.data.get("turn_id") == turn_id]
            reply_text = "".join(deltas)

            print(f"\n{'='*70}")
            print(f"[{i:02d}] 用户: {question}")
            print(f"     回复: {reply_text}")
            if tts_segs:
                seg = tts_segs[-1]
                print(f"     --- TTS Segment ---")
                print(f"     text:      {seg['text']}")
                print(f"     text_zh:   {seg['text_zh']}")
                print(f"     text_ja:   {seg['text_ja']}")
                print(f"     language:  {seg['language']}")
                print(f"     voice:     {seg['voice_emotion']}")
                print(f"     emotion:   {seg['emotion']}")
                print(f"     strength:  {seg['emotion_strength']}")
                print(f"     motion:    {seg['motion']}")
                print(f"     sentiment: {seg['sentiment_level']}")
                print(f"     batch_id:  {seg['batch_id'][:8]}...")
                print(f"     seq/total: {seg['seq']}/{seg['total']}  is_last: {seg['is_last']}")
            else:
                print(f"     [无 TTS segment]")

        print(f"\n{'='*70}")
        print(f"完成: 共 {len(QUESTIONS)} 条问题全部处理")

if __name__ == "__main__":
    main()
