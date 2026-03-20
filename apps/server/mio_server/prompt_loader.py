from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .persona_loader import PersonaLoader


@dataclass(slots=True)
class CharacterProfile:
    data: dict[str, Any]

    def to_prompt(self) -> str:
        lines = ["【Mio 角色设定档】"]
        summary = self.data.get("summary")
        if summary:
            lines.append(f"- 核心概括：{summary}")
        traits = self.data.get("traits", [])
        if traits:
            lines.append(f"- 核心特征：{'、'.join(str(item) for item in traits)}")
        speech_style = self.data.get("speech_style", [])
        if speech_style:
            lines.append(f"- 说话风格：{'；'.join(str(item) for item in speech_style)}")
        motivations = self.data.get("motivations", [])
        if motivations:
            lines.append(f"- 内在动机：{'；'.join(str(item) for item in motivations)}")
        boundaries = self.data.get("boundaries", [])
        if boundaries:
            lines.append(f"- 硬边界：{'；'.join(str(item) for item in boundaries)}")
        return "\n".join(lines)


class PromptLoader:
    def __init__(self, *, prompts_dir: Path, personas_dir: Path) -> None:
        self.prompts_dir = prompts_dir
        self.persona_loader = PersonaLoader(personas_dir)

    def load(self, relative_path: str) -> str:
        file_path = self.prompts_dir / relative_path
        if not file_path.exists():
            raise FileNotFoundError(f"提示词文件不存在: {relative_path}")
        return file_path.read_text(encoding="utf-8")

    def load_optional(self, relative_path: str) -> str | None:
        file_path = self.prompts_dir / relative_path
        if not file_path.exists():
            return None
        return file_path.read_text(encoding="utf-8")

    def load_template(self, relative_path: str, **kwargs: str) -> str:
        text = self.load(relative_path)
        return text.format(**kwargs) if kwargs else text

    def get_base_instruction(self) -> str:
        return self.load("base_instruction.txt")

    def get_security_instruction(self) -> str:
        return self.load("security/anti_injection.txt")

    def get_system_prompt(self, persona: str) -> str:
        persona_prompt = self.persona_loader.get_system_prompt(persona)
        return "\n\n".join(
            [
                self.get_base_instruction(),
                self.get_security_instruction(),
                persona_prompt,
            ]
        )

    def get_character_profile(self, persona: str) -> CharacterProfile:
        return CharacterProfile(self.persona_loader.get_character_profile(persona))

    def get_static_memories(self, persona: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for file_path in self.persona_loader.list_static_memory_files(persona):
            payload = json.loads(file_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                values = payload.get("items", [])
            else:
                values = payload
            for item in values:
                if isinstance(item, dict) and item.get("content"):
                    items.append(item)
        return items

    def get_style_bank_meta(self, persona: str) -> dict[str, Any]:
        persona_dir = self.persona_loader.get_persona_dir(persona)
        meta_path = persona_dir / "style_bank" / "meta.json"
        if not meta_path.exists():
            return {}
        return json.loads(meta_path.read_text(encoding="utf-8"))

    def get_style_bank_corpus_path(self, persona: str) -> Path | None:
        persona_dir = self.persona_loader.get_persona_dir(persona)
        meta = self.get_style_bank_meta(persona)
        configured = meta.get("corpus_path")
        if configured:
            candidate = Path(configured)
            if candidate.is_absolute():
                return candidate
            return persona_dir / "style_bank" / configured
        default = persona_dir / "style_bank" / "corpus.jsonl"
        return default if default.exists() else None
