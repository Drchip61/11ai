from __future__ import annotations

import json
from pathlib import Path


class PersonaLoader:
    def __init__(self, personas_dir: Path) -> None:
        self.personas_dir = personas_dir

    def list_personas(self) -> list[str]:
        if not self.personas_dir.exists():
            return []
        return sorted(
            entry.name
            for entry in self.personas_dir.iterdir()
            if entry.is_dir() and not entry.name.startswith(("_", "."))
        )

    def get_persona_dir(self, persona: str) -> Path:
        persona_dir = self.personas_dir / persona.lower()
        if not persona_dir.is_dir():
            raise ValueError(f"角色不存在: {persona}")
        return persona_dir

    def load_text(self, persona: str, relative_path: str) -> str:
        file_path = self.get_persona_dir(persona) / relative_path
        if not file_path.exists():
            raise FileNotFoundError(f"角色文件不存在: {persona}/{relative_path}")
        return file_path.read_text(encoding="utf-8")

    def load_json(self, persona: str, relative_path: str) -> dict:
        return json.loads(self.load_text(persona, relative_path))

    def get_system_prompt(self, persona: str) -> str:
        return self.load_text(persona, "system_prompt.txt")

    def get_character_profile(self, persona: str) -> dict:
        return self.load_json(persona, "character_profile.json")

    def list_static_memory_files(self, persona: str) -> list[Path]:
        folder = self.get_persona_dir(persona) / "static_memories"
        if not folder.exists():
            return []
        return sorted(path for path in folder.iterdir() if path.suffix == ".json")

    def list_style_bank_files(self, persona: str) -> list[Path]:
        folder = self.get_persona_dir(persona) / "style_bank"
        if not folder.exists():
            return []
        return sorted(path for path in folder.iterdir() if path.suffix in {".json", ".jsonl"})
