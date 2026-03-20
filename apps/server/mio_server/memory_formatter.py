from __future__ import annotations

from typing import Any


def format_context_for_prompt(context: dict[str, Any]) -> str:
    sections = [
        format_relationship_state(context.get("relationship_state", {})),
        format_mio_self_state(context.get("mio_self_state", {})),
        format_recent_summary(context.get("recent_summary")),
        format_profile_records(context.get("viewer_profile_memories", [])),
        format_preference_records(context.get("preferences", [])),
        format_stance_records(context.get("stances", [])),
        format_retrieved_memories(context.get("retrieved_memories", {})),
        format_style_examples(context.get("style_examples", [])),
    ]
    return "\n\n".join(section for section in sections if section)


def format_relationship_state(state: dict[str, Any]) -> str:
    if not state:
        return ""
    return "\n".join(
        [
            "【关系状态】",
            f"- 阶段：{state.get('stage', 'initial_contact')}",
            f"- 亲近度：{state.get('affinity', 0)}",
            f"- 信任度：{state.get('trust', 0)}",
            f"- 温度感：{state.get('warmth', 0)}",
            f"- 摩擦值：{state.get('friction', 0)}",
        ]
    )


def format_mio_self_state(state: dict[str, Any]) -> str:
    if not state:
        return ""
    lines = ["【Mio 当前连续性】"]
    lines.append(f"- 今日基调：{state.get('today_mood', 'neutral')}")
    diary = state.get("diary_summary")
    if diary:
        lines.append(f"- 最近心事：{diary}")
    view = state.get("recent_relationship_view")
    if view:
        lines.append(f"- 她对关系的感受：{view}")
    shares = state.get("pending_shares", [])
    if shares:
        lines.append(f"- 适合之后分享的话题：{'；'.join(str(item) for item in shares[:3])}")
    return "\n".join(lines)


def format_recent_summary(summary: str | None) -> str:
    if not summary:
        return ""
    return f"【最近会话摘要】\n- {summary}"


def format_profile_records(records: list[dict[str, Any]]) -> str:
    if not records:
        return ""
    lines = ["【用户画像与长期事实】"]
    for item in records[:6]:
        category = item.get("category", item.get("payload", {}).get("category", "other"))
        title = item.get("title", "")
        lines.append(f"- [{category}] {title}")
    return "\n".join(lines)


def format_preference_records(records: list[dict[str, Any]]) -> str:
    if not records:
        return ""
    lines = ["【用户偏好与雷区】"]
    for item in records[:6]:
        payload = item.get("payload", {})
        topic = payload.get("topic", item.get("title", ""))
        polarity = payload.get("polarity", "like")
        reason = payload.get("summary")
        if reason:
            lines.append(f"- {polarity}: {topic}（{reason}）")
        else:
            lines.append(f"- {polarity}: {topic}")
    return "\n".join(lines)


def format_stance_records(records: list[dict[str, Any]]) -> str:
    if not records:
        return ""
    lines = ["【用户稳定观点】"]
    for item in records[:4]:
        payload = item.get("payload", {})
        topic = payload.get("topic", item.get("topic", ""))
        statement = payload.get("statement", item.get("title", ""))
        if topic:
            lines.append(f"- 关于{topic}：{statement}")
        else:
            lines.append(f"- {statement}")
    return "\n".join(lines)


def format_retrieved_memories(retrieved: dict[str, list[dict[str, Any]]]) -> str:
    if not retrieved:
        return ""
    sections: list[str] = []
    for kind, title in [
        ("summary", "【相关摘要记忆】"),
        ("episodic", "【相关事件记忆】"),
        ("relationship", "【相关关系记忆】"),
        ("viewer", "【相关用户记忆】"),
        ("stance", "【相关用户观点】"),
        ("static", "【Mio 静态设定记忆】"),
    ]:
        items = retrieved.get(kind) or []
        if not items:
            continue
        lines = [title]
        for item in items[:4]:
            content = item.get("content") or item.get("title") or ""
            if content:
                lines.append(f"- {content}")
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def format_style_examples(examples: list[str]) -> str:
    if not examples:
        return ""
    lines = ["【风格参考】"]
    for index, item in enumerate(examples[:3], start=1):
        lines.append(f"{index}. {item}")
    return "\n".join(lines)


def format_search_result(search_result: dict[str, Any] | None) -> str:
    if not search_result:
        return ""
    facts = search_result.get("facts", [])
    if not facts:
        return ""
    lines = ["【搜索结果】"]
    for index, fact in enumerate(facts[:5], start=1):
        lines.append(f"{index}. {fact}")
    return "\n".join(lines)
