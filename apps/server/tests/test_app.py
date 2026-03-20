from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from mio_server.main import create_app


@pytest.fixture()
def client() -> Iterator[TestClient]:
    app = create_app(database_path=":memory:", start_scheduler=False)
    with TestClient(app) as test_client:
        yield test_client


def _create_session(client: TestClient, user_id: str) -> str:
    response = client.post(
        "/v1/mio/sessions",
        json={
            "user_id": user_id,
            "timezone": "Asia/Shanghai",
            "locale": "zh-CN",
            "capabilities": {"tts": True},
        },
    )
    assert response.status_code == 200
    return response.json()["session_id"]


def _wait_for_turn(client: TestClient, turn_id: str, *, expected_status: str = "completed") -> dict:
    deadline = time.monotonic() + 3
    while True:
        turn = client.app.state.mio.repository.get_turn(turn_id)
        if turn and turn["status"] == expected_status:
            return turn
        if expected_status == "completed" and turn and turn["completed_at"]:
            return turn
        if time.monotonic() > deadline:
            raise AssertionError(f"turn did not reach status {expected_status} in time")
        time.sleep(0.02)


def _run_message(client: TestClient, session_id: str, user_id: str, text: str) -> str:
    response = client.post(
        f"/v1/mio/sessions/{session_id}/messages",
        json={"user_id": user_id, "input": {"type": "text", "text": text}},
    )
    assert response.status_code == 200
    turn_id = response.json()["turn_id"]
    _wait_for_turn(client, turn_id)
    return turn_id


def _seed_layered_memories(client: TestClient, user_id: str = "u_layered") -> tuple[str, str]:
    session_id = _create_session(client, user_id)
    turn_id = _run_message(
        client,
        session_id,
        user_id,
        "我是产品经理，我喜欢看动漫，我觉得远程办公更高效，今天面试完了，好累。",
    )
    return session_id, turn_id


def test_create_session(client: TestClient) -> None:
    response = client.post(
        "/v1/mio/sessions",
        json={
            "user_id": "u_001",
            "timezone": "Asia/Shanghai",
            "locale": "zh-CN",
            "capabilities": {"tts": True, "avatar": False, "push": True},
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["conversation_state"] == "bootstrap"
    assert payload["relationship_stage"] == "initial_contact"
    assert payload["session_id"].startswith("s_")


def test_process_message_writes_layered_memories(client: TestClient) -> None:
    _seed_layered_memories(client, "u_002")

    memory_response = client.get("/v1/mio/users/u_002/memory")
    assert memory_response.status_code == 200
    items = memory_response.json()["items"]
    categories = {item["category"] for item in items}

    assert {"episodic", "relationship", "viewer", "preference", "stance"} <= categories
    viewer_item = next(item for item in items if item["category"] == "viewer")
    assert viewer_item["viewer_category"] == "formal_profile"
    preference_item = next(item for item in items if item["category"] == "preference")
    assert preference_item["topic"]
    stance_item = next(item for item in items if item["category"] == "stance")
    assert stance_item["topic"]


def test_memory_category_filters_and_aliases(client: TestClient) -> None:
    _seed_layered_memories(client, "u_003")

    viewer_items = client.get("/v1/mio/users/u_003/memory", params={"category": "viewer"}).json()["items"]
    profile_items = client.get("/v1/mio/users/u_003/memory", params={"category": "profile"}).json()["items"]
    preference_items = client.get("/v1/mio/users/u_003/memory", params={"category": "preference"}).json()["items"]
    stance_items = client.get("/v1/mio/users/u_003/memory", params={"category": "stance"}).json()["items"]

    assert viewer_items and all(item["category"] == "viewer" for item in viewer_items)
    assert profile_items and all(item["category"] == "viewer" for item in profile_items)
    assert preference_items and all(item["category"] == "preference" for item in preference_items)
    assert stance_items and all(item["category"] == "stance" for item in stance_items)


def test_correct_and_delete_memory_write_audit_logs(client: TestClient) -> None:
    _seed_layered_memories(client, "u_004")
    viewer_items = client.get("/v1/mio/users/u_004/memory", params={"category": "viewer"}).json()["items"]
    target_memory = viewer_items[0]

    correct_response = client.post(
        "/v1/mio/memory/correct",
        json={
            "user_id": "u_004",
            "memory_id": target_memory["memory_id"],
            "correction": {"field": "occupation", "old_value": "产品经理", "new_value": "设计师"},
            "source": {"turn_id": "t_manual_fix"},
        },
    )
    assert correct_response.status_code == 200
    replacement_id = correct_response.json()["replacement_memory_id"]

    delete_response = client.delete(f"/v1/mio/users/u_004/memory/{replacement_id}")
    assert delete_response.status_code == 200

    logs = client.app.state.mio.repository.list_audit_logs("u_004")
    actions = [item["action"] for item in logs]
    assert "correct" in actions
    assert "delete" in actions


def test_reindex_endpoint_and_retrieval_context(client: TestClient) -> None:
    session_id, _turn_id = _seed_layered_memories(client, "u_005")

    reindex_response = client.post("/v1/mio/memory/reindex")
    assert reindex_response.status_code == 200
    assert reindex_response.json()["status"] == "rebuilt"

    state = client.app.state.mio
    assert state.memory_runtime.stores["viewer"].count() >= 1
    assert state.memory_runtime.stores["stance"].count() >= 1
    assert state.memory_runtime.stores["summary"].count() >= 1

    analysis = state.orchestrator.thinker.analyze("我还是觉得远程办公更高效。")
    context = state.orchestrator.context_assembler.assemble(
        user_id="u_005",
        session_id=session_id,
        user_text="我还是觉得远程办公更高效。",
        analysis=analysis,
    )
    assert context["retrieved_memories"]["stance"]


def test_prompt_loader_and_style_bank_assets(client: TestClient) -> None:
    state = client.app.state.mio
    system_prompt = state.prompt_loader.get_system_prompt("mio")
    style_examples = state.style_bank.retrieve(query="我现在有点乱", situation="comfort")

    assert "虚拟陪伴角色" in system_prompt
    assert "安全与边界要求" in system_prompt
    assert style_examples


def test_interrupt_search_turn(client: TestClient) -> None:
    session_id = _create_session(client, "u_006")
    response = client.post(
        f"/v1/mio/sessions/{session_id}/messages",
        json={"user_id": "u_006", "input": {"type": "text", "text": "帮我查一下今天最新的模型版本变更。"}},
    )
    turn_id = response.json()["turn_id"]

    interrupt_response = client.post(
        f"/v1/mio/sessions/{session_id}/interrupt",
        json={"user_id": "u_006", "turn_id": turn_id, "reason": "user_barge_in"},
    )
    assert interrupt_response.status_code == 200
    assert interrupt_response.json()["interrupt_state"] == "requested"

    turn = _wait_for_turn(client, turn_id, expected_status="interrupted")
    assert turn["status"] == "interrupted"


def test_event_bus_replays_sse_payloads(client: TestClient) -> None:
    session_id = _create_session(client, "u_007")
    turn_id = _run_message(client, session_id, "u_007", "我今天面试完了，好累。")

    replayed = client.app.state.mio.event_bus.replay_since(session_id, 0)
    names = [event.event for event in replayed]
    assert "response.created" in names
    assert "response.output_text.delta" in names
    assert "response.completed" in names
    assert client.app.state.mio.repository.get_turn(turn_id)["completed_at"] is not None
