"""
SubVision AI — Per-App / Game Profiles & Multi-ROI Manager.

Allows saving multiple named profiles (each with its own ROI, OCR mode,
overlay mode, color, glossary pack, and optional `.exe` process binding)
and automatically detects the foreground Windows process via pure `ctypes`
(zero extra dependencies).
"""

import os
from typing import Dict, List, Optional, Tuple

from subvision.window_tracker import get_foreground_window_info


def get_foreground_process_name() -> Optional[str]:
    """
    Returns the lowercase executable name (e.g. 'vlc.exe', 'chrome.exe', 'rdr2.exe')
    of the currently focused Windows application, or None on unsupported OS / error.
    """
    info = get_foreground_window_info()
    if info and info.process_name:
        return info.process_name
    return None


def running_programs(proc_root: str = "/proc") -> List[Tuple[str, str]]:
    """
    Linux: (file name, full path) of running programs, newest first. Wayland doesn't tell
    apps which window has focus, so profiles follow what has been started instead.
    """
    found = []
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return []
    for pid in filter(str.isdigit, entries):
        try:
            with open(os.path.join(proc_root, pid, "cmdline"), "rb") as f:
                path = f.read().split(b"\0", 1)[0].decode("utf-8", "replace")
            with open(os.path.join(proc_root, pid, "stat"), encoding="utf-8", errors="replace") as f:
                started = int(f.read().rsplit(")", 1)[1].split()[19])
        except (OSError, IndexError, ValueError):
            continue
        name = path.replace("\\", "/").rsplit("/", 1)[-1]  # Proton games have Windows paths
        if name:
            found.append((started, int(pid), name, path))
    return [(name, path) for _started, _pid, name, path in sorted(found, reverse=True)]


def match_running(manager: "ProfileManager", programs: List[Tuple[str, str]]) -> Optional[str]:
    """The most recently started program that a profile is bound to (lower case)."""
    return next((name.lower() for name, _path in programs if manager.match_process(name)), None)


def guess_game(programs: List[Tuple[str, str]]) -> str:
    """The newest running Windows game, to suggest when saving a profile."""
    return next(
        (
            name
            for name, path in programs
            if name.lower().endswith(".exe") and not path.lower().startswith("c:\\windows")
        ),
        "",
    )


class ProfileManager:
    """Manages named per-game/per-app ROI & appearance profiles inside user settings."""

    DEFAULT_PROFILE_NAME = "Default"

    def __init__(self, profiles_dict: Optional[Dict[str, dict]] = None):
        self.profiles: Dict[str, dict] = {}
        if isinstance(profiles_dict, dict):
            for name, cfg in profiles_dict.items():
                if isinstance(name, str) and name.strip() and isinstance(cfg, dict):
                    self.profiles[name.strip()] = dict(cfg)
        # The Turkish releases saved the default profile under its Turkish name.
        if "Varsayılan" in self.profiles:
            self.profiles.setdefault(self.DEFAULT_PROFILE_NAME, self.profiles.pop("Varsayılan"))

    def list_names(self) -> List[str]:
        names = list(self.profiles.keys())
        if self.DEFAULT_PROFILE_NAME not in names:
            names.insert(0, self.DEFAULT_PROFILE_NAME)
        return names

    def save_profile(
        self,
        name: str,
        roi: Dict[str, int],
        ocr_mode: str,
        overlay_mode: str,
        text_color: str,
        glossary_pack: str = "none",
        process_name: str = "",
        narration: Optional[dict] = None,
    ) -> None:
        clean_name = (name or "").strip() or self.DEFAULT_PROFILE_NAME
        self.profiles[clean_name] = {
            "roi": dict(roi),
            "ocr_mode": ocr_mode,
            "overlay_mode": overlay_mode,
            "text_color": text_color,
            "glossary_pack": glossary_pack,
            "process_name": (process_name or "").strip().lower(),
            **(narration or {}),
        }

    def get_profile(self, name: str) -> Optional[dict]:
        return self.profiles.get(name)

    def delete_profile(self, name: str) -> bool:
        if name == self.DEFAULT_PROFILE_NAME:
            return False
        return self.profiles.pop(name, None) is not None

    def match_process(self, process_name: Optional[str]) -> Optional[str]:
        """Returns the first profile name bound to the given executable name."""
        if not process_name:
            return None
        target = process_name.strip().lower()
        if not target:
            return None
        for prof_name, cfg in self.profiles.items():
            bound = str(cfg.get("process_name") or "").strip().lower()
            if bound and bound == target:
                return prof_name
        return None

    def to_dict(self) -> Dict[str, dict]:
        return {k: dict(v) for k, v in self.profiles.items()}
