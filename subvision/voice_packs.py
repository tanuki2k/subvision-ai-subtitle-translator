"""
SubVision AI — game-specific character and skill voices, in JSON files like the glossary packs.

A pack in `voice_packs/` holds:
  - `characters`: name as shown in the game -> {"race", "gender", "age", "voice", "speed"}
  - `rules`: for characters without a "voice", the first rule whose "when" fits picks one of
    its "voices" (always the same one for a name), with an optional "speed"
  - `skills`: skill name -> voice
"""

import json
import logging
import os
import zlib
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, List, Optional

from subvision.dialogue import sentence_key
from subvision.hardware import get_app_base_dir, get_writable_data_dir
from subvision.narrator import VOICES

log = logging.getLogger(__name__)


def _speed(value: object) -> float:
    try:
        return min(1.2, max(0.8, float(value)))
    except (TypeError, ValueError):
        return 1.0


def _with_speed(voice: str, speed: float) -> str:
    return voice if speed == 1.0 else f"{voice}@{speed:g}"


@dataclass
class VoicePack:
    pack_id: str
    name: str
    characters: Dict[str, dict] = field(default_factory=dict)  # keyed by sentence_key(name)
    rules: List[dict] = field(default_factory=list)
    skills: Dict[str, str] = field(default_factory=dict)

    def _find(self, heading: str) -> Optional[tuple]:
        key = sentence_key(heading)
        if key in self.characters:
            return key, self.characters[key]
        close = [(SequenceMatcher(None, key, other).ratio(), other) for other in self.characters]
        ratio, other = max(close, default=(0.0, ""))
        return (other, self.characters[other]) if ratio >= 0.9 else None

    def character_voice(self, heading: str) -> Optional[str]:
        """The voice for a name heading as read from the screen, or None for the narrator."""
        found = self._find(heading)
        if found is None:
            return None
        key, character = found
        if character.get("voice") in VOICES:
            return _with_speed(character["voice"], _speed(character.get("speed", 1.0)))
        for rule in self.rules:
            when = rule.get("when")
            voices = [v for v in rule.get("voices") or [] if v in VOICES]
            if not isinstance(when, dict) or not voices:
                continue
            # every condition must be written in the character's details; a missing detail never fits
            if not all(
                str(value).lower() == str(character.get(what, "")).lower()
                if what == "gender"
                else str(value).lower() in str(character.get(what, "")).lower()
                for what, value in when.items()
            ):
                continue
            voice = voices[zlib.crc32(key.encode()) % len(voices)]
            return _with_speed(voice, _speed(character.get("speed", rule.get("speed", 1.0))))
        return None


def _load_pack(path: str) -> Optional[VoicePack]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        pack_id = os.path.splitext(os.path.basename(path))[0]
        return VoicePack(
            pack_id=pack_id,
            name=str(raw.get("name") or pack_id).strip(),
            characters={
                sentence_key(name): details
                for name, details in (raw.get("characters") or {}).items()
                if sentence_key(name) and isinstance(details, dict)
            },
            rules=[rule for rule in raw.get("rules") or [] if isinstance(rule, dict)],
            skills={
                str(skill).strip().lower(): voice
                for skill, voice in (raw.get("skills") or {}).items()
                if voice in VOICES
            },
        )
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        log.warning("Skipped voice pack %s: %s", path, exc)
        return None


class VoicePackManager:
    """Loads packs from the app's folder and the user's; a user file replaces one of the same name."""

    def __init__(self, folders: Optional[List[str]] = None) -> None:
        if folders is None:
            folders = [
                os.path.join(get_app_base_dir(), "voice_packs"),
                os.path.join(get_writable_data_dir(), "voice_packs"),
            ]
        self.packs: Dict[str, VoicePack] = {}
        for folder in folders:
            if not os.path.isdir(folder):
                continue
            for name in sorted(os.listdir(folder)):
                if name.lower().endswith(".json"):
                    pack = _load_pack(os.path.join(folder, name))
                    if pack is not None:
                        self.packs[pack.pack_id] = pack
