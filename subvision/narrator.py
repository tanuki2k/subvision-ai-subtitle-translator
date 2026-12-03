"""
SubVision AI — Offline subtitle narration with Kokoro or Piper voices.
"""

import atexit
import importlib.util
import itertools
import logging
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from collections import deque
from typing import Callable, List, Optional, Sequence

import numpy as np

from subvision.dialogue import READ_DEFAULT, panel_segments, split_sentences
from subvision.glossary import extract_speaker_and_body
from subvision.hardware import detect_hardware_profile
from subvision.i18n import ui

log = logging.getLogger(__name__)

PIPER_FILE = "en_US-lessac-medium.onnx"
KOKORO_MODEL = "kokoro-v1.0.onnx"
KOKORO_VOICES = "voices-v1.0.bin"
# The English Kokoro voices as (id prefix, accent, voice, names), listed in menu order. The first
# listed voice that's installed is the default. The prefix starts with the accent: a or b.
_KOKORO_ENGLISH = (
    ("bm", "British", "male", "george fable lewis daniel"),
    ("bf", "British", "female", "emma alice isabella lily"),
    ("am", "American", "male", "michael adam echo eric fenrir liam onyx puck santa"),
    ("af", "American", "female", "heart alloy aoede bella jessica kore nicole nova river sarah sky"),
)
# id -> menu label
VOICES = {
    f"{prefix}_{name}": f"{name.title()} — {accent} {voice} (Kokoro)"
    for prefix, accent, voice, names in _KOKORO_ENGLISH
    for name in names.split()
}
VOICES["piper_lessac"] = "Lessac — American (Piper, fastest)"
_PLAYERS = ("pw-play", "paplay", "aplay")


def kokoro_threads(physical_cores: int) -> int:
    """
    Left to itself, ONNX Runtime keeps nearly every thread busy. On an 8-core processor,
    8 threads were quicker and used less than half the processor time, leaving more for the game.
    """
    return max(1, min(8, physical_cores))


def voice_label(voice_id: str) -> str:
    turkish = VOICES[voice_id]
    # "female" before "male", which it contains
    for english, word in (("British", "İngiliz"), ("American", "Amerikan"), ("female", "kadın"),
                          ("male", "erkek"), ("fastest", "en hızlı")):
        turkish = turkish.replace(english, word)
    return ui(VOICES[voice_id], turkish)


def find_player() -> Optional[str]:
    return next((p for p in map(shutil.which, _PLAYERS) if p), None)


def unavailable_reason(voice_id: str, data_dir: str) -> Optional[str]:
    """Returns why a voice can't be used, or None if it can."""
    if voice_id == "piper_lessac":
        module, package = "piper", "piper-tts"
        files = [PIPER_FILE, PIPER_FILE + ".json"]
    else:
        module, package = "kokoro_onnx", "kokoro-onnx"
        files = [KOKORO_MODEL, KOKORO_VOICES]
    if importlib.util.find_spec(module) is None:
        return ui(f"{package} isn't installed. Run: uv pip install {package}", f"{package} kurulu değil. Şunu çalıştırın: uv pip install {package}")
    for name in files:
        if not os.path.isfile(os.path.join(data_dir, name)):
            return ui(f"Voice file not found: {os.path.join(data_dir, name)}", f"Ses dosyası bulunamadı: {os.path.join(data_dir, name)}")
    if find_player() is None:
        return ui(f"No audio player found ({', '.join(_PLAYERS)}).", f"Ses oynatıcı bulunamadı ({', '.join(_PLAYERS)}).")
    return None


def default_voice(saved: Optional[str], available: Sequence[str]) -> Optional[str]:
    if saved in available:
        return saved
    return next((voice for voice in VOICES if voice in available), None)


class SentenceSpeech:
    """
    Speaks sentences one after another, creating the next while the current one plays.
    Offers kill() and wait() like a player process; neither waits for synthesis.
    """

    def __init__(self, sentences: List[str], synthesize: Callable, play: Callable) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory(prefix="subvision-tts-")
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._player = None
        self._ready: queue.Queue = queue.Queue(maxsize=1)
        self._maker = threading.Thread(target=self._make, args=(sentences, synthesize), daemon=True)
        self._speaker = threading.Thread(target=self._play_all, args=(play,), daemon=True)
        self._maker.start()
        self._speaker.start()

    def _put(self, item) -> None:
        while not self._cancelled.is_set():
            try:
                return self._ready.put(item, timeout=0.1)
            except queue.Full:
                pass

    def _make(self, sentences, synthesize) -> None:
        try:
            for number in itertools.count():
                if number >= len(sentences) or self._cancelled.is_set():
                    break
                path = os.path.join(self._tmp_dir.name, f"{number}.wav")
                synthesize(sentences[number], path)
                self._put(path)
        except Exception:
            log.exception("Narration failed")
        finally:
            self._put(None)

    def _play_all(self, play) -> None:
        try:
            while not self._cancelled.is_set():
                try:
                    path = self._ready.get(timeout=0.1)
                except queue.Empty:
                    continue
                if path is None:
                    break
                with self._lock:
                    if self._cancelled.is_set():
                        break
                    self._player = play(path)
                self._player.wait()
        except Exception:
            log.exception("Narration playback failed")

    def kill(self) -> None:
        with self._lock:
            self._cancelled.set()
            if self._player is not None:
                self._player.kill()

    def wait(self, timeout: Optional[float] = None) -> None:
        if self._player is not None:
            self._player.wait(timeout)

    def join(self, timeout: Optional[float] = None) -> None:
        self._speaker.join(timeout)
        self._maker.join(timeout)


def _write_wav(path: str, samples, rate: int) -> None:
    with wave.open(path, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        wav_file.writeframes((np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16).tobytes())


class VoiceEngines:
    """Loads each speech model once, on first use, and returns speak(text) functions."""

    def __init__(self, data_dir: str) -> None:
        self._data_dir = data_dir
        self._lock = threading.Lock()  # the pronunciation library isn't thread-safe
        self._kokoro = None
        self._piper = None
        atexit.register(self._close)

    def _close(self) -> None:
        self._kokoro = self._piper = None

    def _synthesize(self, voice_id: str, sentence: str, path: str) -> None:
        with self._lock:
            voice_id, _, speed = voice_id.partition("@")  # "bm_lewis@0.9"
            if voice_id == "piper_lessac":
                if self._piper is None:
                    from piper import PiperVoice

                    self._piper = PiperVoice.load(os.path.join(self._data_dir, PIPER_FILE))
                with wave.open(path, "wb") as wav_file:
                    self._piper.synthesize_wav(sentence, wav_file)
                return
            if self._kokoro is None:
                self._kokoro = self._load_kokoro()
            language = "en-gb" if voice_id.startswith("b") else "en-us"
            _write_wav(
                path,
                *self._kokoro.create(sentence, voice=voice_id, lang=language, speed=float(speed or 1.0)),
            )

    def _load_kokoro(self):
        import onnxruntime
        from kokoro_onnx import Kokoro

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = kokoro_threads(detect_hardware_profile().physical_cores)
        session = onnxruntime.InferenceSession(
            os.path.join(self._data_dir, KOKORO_MODEL), options, providers=["CPUExecutionProvider"]
        )
        return Kokoro.from_session(session, os.path.join(self._data_dir, KOKORO_VOICES))

    def speaker(self, voice_id: str) -> Callable:
        """speak() takes text, or (voice id or None, text) pieces; None means this voice."""

        def speak(script) -> SentenceSpeech:
            pieces = [(None, script)] if isinstance(script, str) else script
            return SentenceSpeech(
                [(voice or voice_id, s) for voice, text in pieces for s in split_sentences(text)],
                lambda item, path: self._synthesize(item[0], item[1], path),
                lambda path: subprocess.Popen([find_player(), path]),
            )

        return speak


class Narrator:
    """
    Speaks the newest subtitle only. A line is spoken once it has stopped changing
    for `settle_sec`, and a newer line cuts off the one being spoken.
    """

    def __init__(self, speak: Callable, settle_sec: float = 0.3) -> None:
        self._speak = speak
        self.settle_sec = settle_sec
        self._cond = threading.Condition()
        self._pending: Optional[str] = None
        self._changed_at = 0.0
        self._generation = 0
        self._last: Optional[str] = None
        self._proc = None
        self.dialogue_panel = False  # speak only sentences that weren't on screen before
        self.read_kinds = set(READ_DEFAULT)  # what chat log mode reads besides dialogue
        self.voices: dict = {}  # chat log type -> voice id, where it differs from the narrator
        self._script: Optional[list] = None
        self.cast: Optional[Callable] = None  # type of text -> voice for a character or skill
        self._heard: deque = deque(maxlen=200)  # (group, sentence) pairs
        self._to_remember: list = []
        # How the last subtitle was sorted and what it led to, for the on-screen debug view:
        # {"entries": [(kind, text)], "segments": [(type, text)]}
        self.last_decision: Optional[dict] = None
        threading.Thread(target=self._run, name="SubVision-Narrator", daemon=True).start()

    def say(self, subtitle: str, entries=None) -> None:
        """`entries` are the sorted lines of a chat panel, used in chat log mode."""
        with self._cond:
            remember = []
            script = None
            if self.dialogue_panel:
                sorted_entries = list(entries or [("body", subtitle)])
                segments, remember = panel_segments(sorted_entries, self._heard, self.read_kinds)
                self.last_decision = {"entries": sorted_entries, "segments": list(segments)}
                body = " ".join(text for _kind, text in segments)
                chosen = [(self._voice_for(kind), text) for kind, text in segments]
                if any(voice for voice, _text in chosen):
                    script = chosen
            else:
                _speaker, body = extract_speaker_and_body(subtitle.strip())
                self.last_decision = {
                    "entries": [("body", subtitle)],
                    "segments": [(None, body)] if body else [],
                }
            if not body or body == self._last:
                return
            self._last = body
            self._interrupt()
            self._pending = body
            self._to_remember = remember
            self._script = script
            self._changed_at = time.monotonic()
            self._cond.notify()

    def _voice_for(self, kind: Optional[str]) -> Optional[str]:
        """A character's or skill's own voice, else the one for its type of text."""
        if kind is None:
            return None
        own = self.cast(kind) if self.cast else None
        return own or self.voices.get(kind.partition(":")[0])

    def set_speak(self, speak: Callable) -> None:
        """Switches voice. Anything being spoken is stopped."""
        self.stop()
        self._speak = speak

    def forget(self) -> None:
        """The subtitle left the screen, so the same line counts as new next time."""
        with self._cond:
            self._last = None

    def stop(self) -> None:
        with self._cond:
            self._last = None
            self._heard.clear()
            self._pending = None
            self._interrupt()

    def _interrupt(self) -> None:
        # Caller holds the lock.
        self._generation += 1
        if self._proc is not None:
            self._proc.kill()
            self._proc.wait()
            self._proc = None

    def _run(self) -> None:
        while True:
            with self._cond:
                while self._pending is None:
                    self._cond.wait()
                remaining = self._changed_at + self.settle_sec - time.monotonic()
                if remaining > 0:
                    self._cond.wait(remaining)
                    continue
                text, self._pending = self._pending, None
                if self.dialogue_panel:
                    # Remembered only now, so a replaced line isn't lost before it's spoken.
                    self._heard.extend(self._to_remember)
                    text = self._script or text  # pieces with their voices
                generation = self._generation
            try:
                proc = self._speak(text)  # slow: synthesis runs without the lock
            except Exception:
                log.exception("Narration failed")
                continue
            with self._cond:
                if generation == self._generation:
                    self._proc = proc
                    continue
            # A newer line arrived while this one was being synthesised.
            proc.kill()
            proc.wait()
