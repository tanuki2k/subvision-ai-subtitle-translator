"""
SubVision AI Studio — Oyunlar, Diziler, Filmler ve Yayınlar İçin Evrensel Lokal (EN -> TR) Anlık Altyazı Çevirici
Mimari: Uyarlanabilir CTranslate2 (INT8/FP32) + RapidOCR (ONNX CPU) + Opsiyonel Bağlam/Ses Katmanı + Şeffaf Overlay
"""

import ctypes
import json
import os
import sys
import time
import traceback
import webbrowser
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import QRect, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QFont, QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from subvision.audio_whisper import AudioCaptureTranslateWorker, detect_audio_capabilities
from subvision.context_translator import (
    BACKEND_DEEPL,
    BACKEND_GEMINI,
    BACKEND_LOCAL_CT2,
    BACKEND_OLLAMA,
    BACKEND_OPENAI_COMPAT,
    DEFAULT_ENDPOINTS,
    DEFAULT_MODELS,
    ContextAwareTranslator,
    ContextBackendConfig,
)
from subvision.custom_glossary import CustomGlossaryManager
from subvision.dialogue import PREVIEW_LINES, READ_DEFAULT, READ_OPTIONS, SKILLS
from subvision.exporters import (
    HistoryEntry,
    export_history_to_anki_csv,
    export_history_to_srt,
)
from subvision.glossary_hub import CommunityGlossaryHub, RemoteGlossaryItem
from subvision.hardware import (
    PROFILE_AUTO,
    PROFILE_BALANCED,
    PROFILE_ECO,
    PROFILE_PERFORMANCE,
    HardwareProfile,
    RuntimeTuning,
    apply_thread_env_defaults,
    compute_runtime_tuning,
    detect_hardware_profile,
    format_hardware_summary,
    get_app_base_dir,
    get_ui_font_family,
    get_writable_data_dir,
)
from subvision.i18n import LanguageManager, set_ui_language, ui
from subvision.language_packs import DEFAULT_LANG_PAIR, LanguagePackManager
from subvision.narrator import (
    VOICES,
    Narrator,
    VoiceEngines,
    default_voice,
    unavailable_reason,
    voice_label,
)
from subvision.ocr_engine import SubtitleOCREngine
from subvision.overlay_ui import OCRDebugOverlay, ROISelectorOverlay, SubtitleOverlayWindow
from subvision.portal_capture import PortalCapture, helper_available
from subvision.profiles import (
    ProfileManager,
    get_foreground_process_name,
    guess_game,
    match_running,
    running_programs,
)
from subvision.region_picker import pick_region
from subvision.remote_control import serve as serve_remote_commands
from subvision.screen_capture import ScreenShareCapture, needs_screen_share
from subvision.translator import LocalEnTrTranslator, detect_mps_available
from subvision.ui_widgets import (
    ColorDotSwatch,
    FlatComboBox,
    FlatSwitch,
    SidebarNavButton,
    TelemetryCard,
    create_app_icon,
    create_app_pixmap,
    make_flat_icon,
)
from subvision.updater import (
    UpdateCheckerThread,
    UpdateDownloadThread,
    UpdateInfo,
    apply_downloaded_update,
    is_trusted_update_url,
)
from subvision.vocab_learner import VocabNotebook, extract_study_words
from subvision.voice_packs import VoicePackManager
from subvision.window_tracker import (
    TargetWindowSpec,
    list_visible_windows,
)
from subvision.workers import (
    BenchmarkWorker,
    CaptureTranslateWorker,
    ModelLoaderThread,
)
from subvision.workers import (
    LatestTextSlot as LatestTextSlot,
)

APP_VERSION = "1.6.0"
DEFAULT_WINDOW_WIDTH = 1080  # the Settings page needs about this much to fit across
APP_TITLE = f"SubVision AI v{APP_VERSION} — Real-Time Subtitle Studio (EN -> TR)"
DATA_DIR = get_writable_data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "user_settings.json")
CRASH_LOG_PATH = os.path.join(DATA_DIR, "crash.log")

# Windows Global Hotkey Sabitleri (Admin yetkisi gerektirmez)
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
VK_FUNCTION_KEYS: Dict[str, int] = {f"F{i}": 0x6F + i for i in range(1, 13)}


class _GlossaryHubFetchThread(QThread):
    """Background thread that fetches community glossary catalog from GitHub."""

    fetched = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, hub: CommunityGlossaryHub, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._hub = hub

    def run(self) -> None:
        try:
            items = self._hub.fetch_catalog()
            self.fetched.emit(items)
        except Exception as exc:
            self.failed.emit(str(exc))


class _GlossaryHubInstallThread(QThread):
    """Background thread that downloads and installs a selected community glossary pack."""

    installed = pyqtSignal(str, str)
    failed = pyqtSignal(str)

    def __init__(
        self,
        hub: CommunityGlossaryHub,
        item: RemoteGlossaryItem,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._hub = hub
        self._item = item

    def run(self) -> None:
        try:
            path = self._hub.install_pack(self._item)
            self.installed.emit(self._item.pack_id, path)
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(create_app_icon())

        # Studio 2.0 geniş ekran sol kenar çubuklu modern pencere boyutu
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
        min_w = min(820, max(720, avail.width() - 40))
        min_h = min(560, max(500, avail.height() - 40))
        init_w = min(DEFAULT_WINDOW_WIDTH, max(min_w, avail.width() - 60))
        init_h = min(636, max(min_h, avail.height() - 60))
        self.setMinimumSize(min_w, min_h)
        self.resize(init_w, init_h)

        self.settings = self._load_settings()
        self.screen_capture: Optional[ScreenShareCapture] = None
        self._select_region_after_share = False
        self._start_after_share = False
        env_lang = os.environ.get("SUBVISION_UI_LANG", "").strip().lower()
        self.i18n = LanguageManager(env_lang or self.settings.get("ui_language", "en"))
        set_ui_language(self.i18n.lang)
        problems = {voice: unavailable_reason(voice, DATA_DIR) for voice in VOICES}
        self._voices = [voice for voice in VOICES if problems[voice] is None]
        self._narration_problem = None if self._voices else problems[next(iter(VOICES))]
        self._voice = default_voice(self.settings.get("voice"), self._voices)
        self._voice_engines = VoiceEngines(DATA_DIR)
        self._preview = None  # the voice example being played
        self.voice_packs = VoicePackManager()
        self._unvoiced: set = set()  # speakers already reported as missing from the pack
        self.narrator: Optional[Narrator] = (
            Narrator(self._voice_engines.speaker(self._voice)) if self._voice else None
        )
        self.profile_manager = ProfileManager(self.settings.get("profiles"))
        saved_window_roi = self.settings.get("window_roi")
        self.window_roi = saved_window_roi if isinstance(saved_window_roi, dict) else None
        self.custom_glossary = CustomGlossaryManager()
        self.custom_glossary.set_active_pack(str(self.settings.get("glossary_pack", "none")))
        self.lang_pack_manager = LanguagePackManager()
        self.glossary_hub = CommunityGlossaryHub()
        self.vocab_notebook = VocabNotebook()
        self._glossary_hub_thread: Optional[QThread] = None
        self._hotkeys: Dict[str, str] = {
            "roi": str((self.settings.get("hotkeys") or {}).get("roi", "F7")),
            "toggle": str((self.settings.get("hotkeys") or {}).get("toggle", "F8")),
            "sample": str((self.settings.get("hotkeys") or {}).get("sample", "F9")),
        }
        self._history_entries: List[HistoryEntry] = []
        self._session_start_ts: float = time.monotonic()
        self._force_quit: bool = False
        self._last_auto_proc: str = ""
        self.tray_icon: Optional[QSystemTrayIcon] = None

        self.roi: Dict[str, int] = self._validate_roi(self.settings.get("roi"))
        self._resume_after_roi = False
        self._restore_window_after_roi = False
        self._restore_overlay_after_roi = False
        self._retired_workers: List[QThread] = []

        saved_target_proc = str(self.settings.get("target_app_process", "") or "").strip().lower()
        saved_target_title = str(self.settings.get("target_app_title", "") or "").strip()
        self._target_window: Optional[TargetWindowSpec] = (
            TargetWindowSpec(hwnd=0, process_name=saved_target_proc, title=saved_target_title)
            if (saved_target_proc or saved_target_title)
            else None
        )

        # Evrensel Donanım & İşlemci (CPU / ISA) Algılama + Uyarlanabilir Çalışma Profili
        self.hw_profile: HardwareProfile = detect_hardware_profile(query_ct2=True)
        saved_perf_profile = self.settings.get("performance_profile", PROFILE_AUTO)
        self.tuning: RuntimeTuning = compute_runtime_tuning(self.hw_profile, saved_perf_profile)
        apply_thread_env_defaults(self.tuning)

        self._local_translator = LocalEnTrTranslator(
            cpu_threads=self.tuning.nmt_threads,
            compute_type_candidates=self.tuning.compute_type_candidates,
            lang_pair=self.settings.get("lang_pair", DEFAULT_LANG_PAIR),
            device=self.settings.get("nmt_device", "cpu"),
        )
        self.translator = ContextAwareTranslator(
            local_translator=self._local_translator,
            config=self._build_context_config_from_settings(),
            custom_glossary=self.custom_glossary,
        )

        saved_ocr_mode = self.settings.get("ocr_mode", self.tuning.default_ocr_mode)
        self.ocr_engine = SubtitleOCREngine(
            use_color_mask=(saved_ocr_mode != "full_ocr"),
            ocr_mode=saved_ocr_mode,
            tuning=self.tuning,
            lazy_init=True,
        )
        self.worker: Optional[CaptureTranslateWorker] = None
        self.audio_worker: Optional[AudioCaptureTranslateWorker] = None
        self.bench_worker: Optional[BenchmarkWorker] = None
        self.update_thread: Optional[UpdateCheckerThread] = None
        self._update_download_thread: Optional[UpdateDownloadThread] = None
        self._latest_release_url: str = ""
        self._prev_tr_backend: str = str(
            self.settings.get("translation_backend", BACKEND_LOCAL_CT2)
        )
        self._initializing: bool = True

        self.overlay = SubtitleOverlayWindow()
        self.ocr_debug_overlay = OCRDebugOverlay()
        self.roi_selector = ROISelectorOverlay(
            on_selected=self._on_roi_selected,
            on_cancelled=self._on_roi_cancelled,
        )

        default_overlay_mode = "cover" if self.hw_profile.capture_exclude_supported else "above"
        self._selected_color = self.settings.get("text_color", "#F59E0B")
        self._selected_overlay_mode = self.settings.get("overlay_mode", default_overlay_mode)

        # Oyun, Dizi, Film ve Belgesellerden Gerçekçi Test Diyalogları
        self._sample_idx = 0
        self._samples: List[Tuple[str, str]] = [
            (
                ui("TV / Drama", "Dizi / Drama"),
                "Detective: Everything we found in that room points to a much bigger conspiracy.",
            ),
            (
                ui("Game / RPG", "Oyun / RPG"),
                "Arthur: Stay close to me, the woods ahead are crawling with bounty hunters.",
            ),
            (
                ui("Sci-Fi", "Bilim Kurgu"),
                "Commander: If we cross the event horizon, there's no turning back for any of us.",
            ),
            (
                ui("Documentary", "Belgesel"),
                "For centuries, this ancient civilization remained completely hidden beneath the jungle.",
            ),
            (
                ui("Action", "Aksiyon"),
                "Hold on tight! I'm gonna take the shortcut through the old tunnel!",
            ),
            (
                ui("Thriller", "Gerilim"),
                "We need to talk before they realize what really happened last night.",
            ),
        ]

        self._build_ui()
        self._apply_saved_appearance()
        self._initializing = False
        self.overlay.show()
        self.overlay.align_to_roi(self.roi)

        self._register_global_hotkeys()
        self._setup_system_tray()
        self._auto_profile_timer = QTimer(self)
        self._auto_profile_timer.setInterval(2000)
        self._auto_profile_timer.timeout.connect(self._check_foreground_profile)
        if self.settings.get("auto_switch_profiles", False):
            self._auto_profile_timer.start()

        self._start_model_loading()
        if self.settings.get("check_updates_on_startup", False):
            QTimer.singleShot(2500, lambda: self.check_for_updates_async(silent=True))

    def _build_context_config_from_settings(self) -> ContextBackendConfig:
        return ContextBackendConfig(
            backend=str(self.settings.get("translation_backend", BACKEND_LOCAL_CT2)),
            endpoint=str(self.settings.get("translation_endpoint", "")),
            model=str(self.settings.get("translation_model", "")),
            api_key=str(self.settings.get("translation_api_key", "")),
            context_window=int(self.settings.get("context_window", 3)),
            timeout_sec=float(self.settings.get("context_timeout_sec", 3.0)),
        )

    def _default_roi(self) -> Dict[str, int]:
        screen = QGuiApplication.primaryScreen()
        dpr = 1.0 if sys.platform == "darwin" else (screen.devicePixelRatio() if screen else 1.0)
        sg = screen.geometry() if screen else None
        sw = sg.width() if sg else 1920
        sh = sg.height() if sg else 1080

        w = int(sw * 0.56)
        h = 105
        x = (sw - w) // 2
        y = sh - h - 65
        return {
            "left": int(x * dpr),
            "top": int(y * dpr),
            "width": int(w * dpr),
            "height": int(h * dpr),
            "qt_left": x,
            "qt_top": y,
            "qt_width": w,
            "qt_height": h,
        }

    def _validate_roi(self, raw_roi: object) -> Dict[str, int]:
        if not isinstance(raw_roi, dict):
            return self._default_roi()
        try:
            left = int(round(raw_roi["left"]))
            top = int(round(raw_roi["top"]))
            width = max(40, int(round(raw_roi["width"])))
            height = max(18, int(round(raw_roi["height"])))
            qt_left = int(round(raw_roi.get("qt_left", left)))
            qt_top = int(round(raw_roi.get("qt_top", top)))
            qt_width = max(40, int(round(raw_roi.get("qt_width", width))))
            qt_height = max(18, int(round(raw_roi.get("qt_height", height))))
            if sys.platform == "darwin":
                # macOS'ta MSS mantıksal nokta koordinatlarını kullanır;
                # eski 2x Retina ölçekli kayıtları otomatik onar.
                left, top, width, height = qt_left, qt_top, qt_width, qt_height
            return {
                "left": left,
                "top": top,
                "width": width,
                "height": height,
                "qt_left": qt_left,
                "qt_top": qt_top,
                "qt_width": qt_width,
                "qt_height": qt_height,
            }
        except Exception:
            return self._default_roi()

    def _load_settings(self) -> dict:
        defaults = {
            "lang_pair": DEFAULT_LANG_PAIR,
            "nmt_device": "cpu",
            "context_window": 3,
            "context_timeout_sec": 3.0,
        }
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    defaults.update(loaded)
                else:
                    raise ValueError("Settings root is not a JSON object")
            except Exception:
                try:
                    backup = f"{CONFIG_PATH}.corrupt.{int(time.time())}"
                    os.replace(CONFIG_PATH, backup)
                except OSError:
                    pass
        return defaults

    def _save_settings(self) -> None:
        if getattr(self, "_initializing", False):
            return
        data = dict(self.settings)
        data.update(
            {
                "roi": self.roi,
                "font_size": self.slider_font.value(),
                "bg_alpha": self.slider_alpha.value(),
                "text_color": self._selected_color,
                "overlay_mode": self._selected_overlay_mode,
                "ocr_mode": self.combo_ocr_mode.currentData(),
                "performance_profile": self.combo_perf_profile.currentData(),
                "lang_pair": (
                    self.lang_pair_combo.currentData()
                    if hasattr(self, "lang_pair_combo")
                    else self.settings.get("lang_pair", DEFAULT_LANG_PAIR)
                ),
                "nmt_device": (
                    "mps"
                    if (hasattr(self, "chk_mps_accel") and self.chk_mps_accel.isChecked())
                    else "cpu"
                ),
                "show_bilingual": self.chk_bilingual.isChecked(),
                "auto_fit_font": self.chk_autofit.isChecked(),
                "ui_language": self.combo_ui_lang.currentData() if hasattr(self, "combo_ui_lang") else self.i18n.lang,
                "translation_backend": self.combo_tr_backend.currentData() if hasattr(self, "combo_tr_backend") else BACKEND_LOCAL_CT2,
                "translation_endpoint": self.edit_tr_endpoint.text().strip() if hasattr(self, "edit_tr_endpoint") else "",
                "translation_model": self.edit_tr_model.text().strip() if hasattr(self, "edit_tr_model") else "",
                "translation_api_key": self.edit_tr_apikey.text().strip() if hasattr(self, "edit_tr_apikey") else "",
                "context_window": int(self.settings.get("context_window", 3)),
                "context_timeout_sec": float(self.settings.get("context_timeout_sec", 3.0)),
                "input_source": self.combo_input_source.currentData() if hasattr(self, "combo_input_source") else "ocr",
                "whisper_model": self.combo_whisper_model.currentData() if hasattr(self, "combo_whisper_model") else "tiny.en",
                "check_updates_on_startup": self.chk_auto_update.isChecked() if hasattr(self, "chk_auto_update") else True,
                "glossary_pack": self.combo_glossary_pack.currentData() if hasattr(self, "combo_glossary_pack") else self.custom_glossary.active_pack_id,
                "profiles": self.profile_manager.to_dict(),
                "auto_switch_profiles": self.chk_auto_profile.isChecked() if hasattr(self, "chk_auto_profile") else False,
                "hotkeys": dict(self._hotkeys),
                "voice": self.combo_voice.currentData() if getattr(self, "_voices", None) and hasattr(self, "combo_voice") else self.settings.get("voice"),
                "voice_pack": self.combo_voice_pack.currentData() if hasattr(self, "combo_voice_pack") else self.settings.get("voice_pack", "off"),
                "skill_voices_on": self.chk_skill_voices.isChecked() if hasattr(self, "chk_skill_voices") else bool(self.settings.get("skill_voices_on", False)),
                "skill_voices": self._skill_voices() if getattr(self, "_voices", None) and hasattr(self, "_skill_voice_combos") else self.settings.get("skill_voices"),
                "separate_voices": self.chk_separate_voices.isChecked() if hasattr(self, "chk_separate_voices") else bool(self.settings.get("separate_voices", False)),
                "chat_log_voices": self._chat_voices() if getattr(self, "_voices", None) and hasattr(self, "_chat_voice_combos") else self.settings.get("chat_log_voices"),
                "chat_log_read": self._chat_read() if hasattr(self, "_chat_read_switches") else self.settings.get("chat_log_read"),
                "dialogue_panel": self.chk_dialogue_panel.isChecked() if hasattr(self, "chk_dialogue_panel") else bool(self.settings.get("dialogue_panel", False)),
                "window_roi": self.window_roi,
                "narrate": self.chk_narrate.isChecked() if hasattr(self, "chk_narrate") else bool(self.settings.get("narrate", False)),
                "minimize_to_tray": self.chk_minimize_tray.isChecked() if hasattr(self, "chk_minimize_tray") else False,
                "target_app_process": self._target_window.process_name if self._target_window else "",
                "target_app_title": self._target_window.title if self._target_window else "",
            }
        )
        self.settings = data
        tmp_path = f"{CONFIG_PATH}.tmp"
        try:
            parent = os.path.dirname(os.path.abspath(CONFIG_PATH))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            if os.name != "nt":
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
            os.replace(tmp_path, CONFIG_PATH)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def _format_hw_badge_text(self) -> str:
        ctype = self.translator.active_compute_type.upper()
        return (
            f"{self.hw_profile.short_cpu_label}  ·  "
            f"{self.hw_profile.physical_cores}C/{self.hw_profile.logical_cores}T  ·  "
            f"{ctype} ({self.translator.cpu_threads}T)  ·  "
            f"{self.tuning.scan_fps} FPS  ·  0 MB VRAM"
        )

    def _build_ui(self) -> None:
        ui_font = get_ui_font_family()
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget#centralWidget, QScrollArea {{
                background-color: #0A0A0C;
                color: #FAFAFA;
                font-family: '{ui_font}', 'Segoe UI', 'Inter', -apple-system, sans-serif;
            }}
            QLabel {{
                background-color: transparent;
                color: #E4E4E7;
                font-family: '{ui_font}', 'Segoe UI', 'Inter', -apple-system, sans-serif;
            }}
            QFrame#sidebarRail {{
                background-color: #111113;
                border: none;
                border-right: 1px solid #222227;
            }}
            QFrame#studioPanel {{
                background-color: #141417;
                border: 1px solid #24242A;
                border-radius: 10px;
            }}
            QFrame#stagePanel {{
                background-color: #111114;
                border: 1px solid #24242A;
                border-radius: 11px;
            }}
            QFrame#stepCard {{
                background-color: #141417;
                border: 1px solid #24242A;
                border-radius: 10px;
            }}
            QPushButton {{
                background-color: #1B1B21;
                color: #E4E4E7;
                border: 1px solid #2B2B34;
                border-radius: 7px;
                padding: 7px 13px;
                font-size: 8.8pt;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: #23232B;
                border-color: #3F3F4A;
                color: #FFFFFF;
            }}
            QPushButton:pressed {{
                background-color: #16161B;
            }}
            QPushButton:disabled {{
                background-color: #121216;
                color: #52525B;
                border-color: #1E1E24;
            }}
            QComboBox {{
                background-color: #141417;
                border: 1px solid #26262E;
                border-radius: 8px;
                padding: 6px 26px 6px 11px;
                min-height: 22px;
                color: #FAFAFA;
                font-size: 8.8pt;
                font-weight: 500;
            }}
            QComboBox:hover {{
                border-color: #3F3F4A;
                background-color: #1A1A20;
            }}
            QComboBox:disabled {{
                color: #52525B;
                background-color: #121215;
                border-color: #1E1E24;
            }}
            QComboBox::drop-down {{
                border: none;
                width: 24px;
            }}
            QComboBox QAbstractItemView {{
                background-color: #16161A;
                color: #F4F4F5;
                selection-background-color: #272730;
                selection-color: #FFFFFF;
                border: 1px solid #32323C;
                outline: none;
                padding: 4px;
            }}
            QSlider {{
                background-color: transparent;
            }}
            QSlider::groove:horizontal {{
                border: none;
                height: 3px;
                background: #27272E;
                border-radius: 1px;
            }}
            QSlider::sub-page:horizontal {{
                background: #FAFAFA;
                border-radius: 1px;
            }}
            QSlider::handle:horizontal {{
                background: #FAFAFA;
                border: 1px solid #09090B;
                width: 12px;
                height: 12px;
                margin: -5px 0;
                border-radius: 6px;
            }}
            QSlider::handle:horizontal:hover {{
                background: #F59E0B;
                border-color: #09090B;
            }}
            QListWidget {{
                background-color: #101013;
                border: 1px solid #222228;
                border-radius: 8px;
                color: #E4E4E7;
                font-size: 9pt;
                padding: 4px;
                outline: none;
            }}
            QListWidget::item {{
                padding: 0px;
                border-bottom: 1px solid #1E1E24;
                border-radius: 6px;
                margin-bottom: 2px;
            }}
            QListWidget::item:hover {{
                background-color: #17171C;
            }}
            QListWidget::item:selected {{
                background-color: #1F1F26;
                color: #FFFFFF;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 5px;
                margin: 2px 0;
            }}
            QScrollBar::handle:vertical {{
                background: #2A2A32;
                border-radius: 2px;
                min-height: 24px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: #52525E;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            """
        )

        central = QWidget()
        central.setObjectName("centralWidget")
        self.setCentralWidget(central)

        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ═════════════════════════════════════════════════════════════════════
        # 1. SOL NAVİGASYON RAYI (218 px — Studio 2.0 Sidebar)
        # ═════════════════════════════════════════════════════════════════════
        sidebar = QFrame()
        sidebar.setObjectName("sidebarRail")
        sidebar.setFixedWidth(218)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(14, 18, 14, 14)
        sb_lay.setSpacing(18)

        # Marka Başlığı (Konsept A · Cinema Frame)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(2, 0, 2, 0)
        brand_row.setSpacing(10)

        logo_lbl = QLabel()
        logo_lbl.setPixmap(create_app_pixmap(30))
        logo_lbl.setFixedSize(30, 30)
        logo_lbl.setStyleSheet("border: none; background: transparent;")
        brand_row.addWidget(logo_lbl)

        brand_txt_col = QVBoxLayout()
        brand_txt_col.setSpacing(0)
        brand_top = QHBoxLayout()
        brand_top.setSpacing(6)

        title_lbl = QLabel("SubVision")
        title_lbl.setFont(QFont(ui_font, 11, QFont.Weight.Bold))
        title_lbl.setStyleSheet("color: #FAFAFA; letter-spacing: -0.2px;")
        brand_top.addWidget(title_lbl)

        ver_lbl = QLabel(f"v{APP_VERSION}")
        ver_lbl.setStyleSheet("color: #71717A; font-size: 7.5pt; font-weight: 600;")
        brand_top.addWidget(ver_lbl)
        brand_top.addStretch(1)
        brand_txt_col.addLayout(brand_top)

        sub_lbl = QLabel("Subtitle Studio")
        sub_lbl.setStyleSheet("color: #71717A; font-size: 7.6pt; font-weight: 500;")
        brand_txt_col.addWidget(sub_lbl)

        brand_row.addLayout(brand_txt_col, stretch=1)
        sb_lay.addLayout(brand_row)

        # Navigasyon Öğeleri (Stüdyo / Görünüm / Geçmiş / Ayarlar)
        nav_col = QVBoxLayout()
        nav_col.setSpacing(4)

        self.btn_tab_main = SidebarNavButton(self.i18n.t("tab_studio"))
        self.btn_tab_appearance = SidebarNavButton(self.i18n.t("tab_appearance"))
        self.btn_tab_history = SidebarNavButton(self.i18n.t("tab_history"))
        self.btn_tab_settings = SidebarNavButton(self.i18n.t("tab_settings"))

        for idx, b in enumerate(
            (
                self.btn_tab_main,
                self.btn_tab_appearance,
                self.btn_tab_history,
                self.btn_tab_settings,
            )
        ):
            b.clicked.connect(lambda checked=False, i=idx: self._switch_tab(i))
            nav_col.addWidget(b)

        sb_lay.addLayout(nav_col)
        sb_lay.addStretch(1)

        # Alt Sabit Yardımcı Bölge: Motor Durum Kartı + Kısayol Tuşları
        status_card = QFrame()
        status_card.setStyleSheet(
            """
            QFrame {
                background-color: #151519;
                border: 1px solid #24242A;
                border-radius: 8px;
            }
            """
        )
        sc_lay = QVBoxLayout(status_card)
        sc_lay.setContentsMargins(11, 10, 11, 10)
        sc_lay.setSpacing(6)

        st_top = QHBoxLayout()
        st_top.setSpacing(7)
        self._status_dot = QFrame()
        self._status_dot.setFixedSize(7, 7)
        self._status_dot.setStyleSheet("background-color: #F59E0B; border-radius: 3px; border: none;")
        st_top.addWidget(self._status_dot)

        self.lbl_model_status = QLabel(ui("Preparing...", "Hazırlanıyor..."))
        self.lbl_model_status.setStyleSheet(
            "color: #FAFAFA; font-size: 8.4pt; font-weight: 600; border: none; background: transparent;"
        )
        st_top.addWidget(self.lbl_model_status, stretch=1)
        sc_lay.addLayout(st_top)

        self.lbl_engine_meta = QLabel(
            f"{self.translator.active_compute_type.upper()} · {self.tuning.scan_fps} FPS · 0 MB VRAM"
        )
        self.lbl_engine_meta.setStyleSheet(
            "color: #71717A; font-size: 7.2pt; font-weight: 600; border: none; background: transparent;"
        )
        sc_lay.addWidget(self.lbl_engine_meta)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(2)
        self.progress_bar.setStyleSheet(
            """
            QProgressBar {
                border: none;
                border-radius: 1px;
                background-color: #24242A;
            }
            QProgressBar::chunk {
                background-color: #FAFAFA;
                border-radius: 1px;
            }
            """
        )
        sc_lay.addWidget(self.progress_bar)
        sb_lay.addWidget(status_card)

        # Kısayol Tuş Rozetleri (F7 · F8 · F9)
        hk_footer = QHBoxLayout()
        hk_footer.setContentsMargins(0, 0, 0, 0)
        hk_footer.setSpacing(4)
        self._hk_cap_labels: Dict[str, QLabel] = {}
        for hk_id, hk_name in (("roi", ui("Region", "Alan")), ("toggle", ui("Start", "Başlat")), ("sample", "Test")):
            pair = QHBoxLayout()
            pair.setSpacing(3)
            cap = QLabel(self._hotkeys.get(hk_id, "F7"))
            cap.setStyleSheet(
                "color: #D4D4D8; background-color: #1B1B21; border: 1px solid #2B2B34; "
                "border-radius: 4px; padding: 1px 4px; font-size: 7pt; font-weight: 700;"
            )
            self._hk_cap_labels[hk_id] = cap
            pair.addWidget(cap)
            nm = QLabel(hk_name)
            nm.setStyleSheet("color: #71717A; font-size: 7.2pt; font-weight: 500;")
            pair.addWidget(nm)
            hk_footer.addLayout(pair)
            if hk_id != "sample":
                hk_footer.addStretch(1)
        sb_lay.addLayout(hk_footer)

        root_layout.addWidget(sidebar)

        # ═════════════════════════════════════════════════════════════════════
        # 2. SAĞ ANA ÇALIŞMA TUVALİ (QStackedWidget)
        # ═════════════════════════════════════════════════════════════════════
        self.stack = QStackedWidget()
        self.stack.setStyleSheet("QStackedWidget { background-color: #0A0A0C; border: none; }")
        root_layout.addWidget(self.stack, stretch=1)

        # ─────────────────────────────────────────────────────────────────────
        # SAYFA 0: STÜDYO (Tek Satır Komut Çubuğu + Canlı Sahne + Hızlı Kontroller)
        # ─────────────────────────────────────────────────────────────────────
        page_main = QWidget()
        page_main.setObjectName("studioPage")
        page_main.setStyleSheet("QWidget#studioPage { background-color: #0A0A0C; }")
        page_main_lay = QVBoxLayout(page_main)
        page_main_lay.setContentsMargins(22, 18, 22, 18)
        page_main_lay.setSpacing(14)

        # A) TEK SATIR KOMUT ÇUBUĞU (Hedef Uygulama + Alan Seç + Başlat CTA)
        cmd_row = QHBoxLayout()
        cmd_row.setSpacing(9)

        # Hedef Uygulama Seçici Çerçevesi
        target_wrap = QFrame()
        target_wrap.setToolTip(self.i18n.t("target_app_tooltip"))
        target_wrap.setStyleSheet(
            """
            QFrame {
                background-color: #141417;
                border: 1px solid #26262E;
                border-radius: 8px;
            }
            """
        )
        tw_lay = QHBoxLayout(target_wrap)
        tw_lay.setContentsMargins(10, 3, 5, 3)
        tw_lay.setSpacing(7)

        self._target_dot = QFrame()
        self._target_dot.setFixedSize(7, 7)
        self._target_dot.setStyleSheet("background-color: #52525B; border-radius: 3px; border: none;")
        tw_lay.addWidget(self._target_dot)

        self.combo_target_app = FlatComboBox(on_before_popup=self._refresh_target_windows)
        self.combo_target_app.setMinimumHeight(30)
        self.combo_target_app.setStyleSheet(
            """
            QComboBox {
                background-color: transparent;
                border: none;
                padding: 4px 24px 4px 2px;
                color: #FAFAFA;
                font-size: 8.8pt;
                font-weight: 600;
            }
            QComboBox:disabled {
                color: #71717A;
                background-color: transparent;
            }
            """
        )
        self.combo_target_app.setToolTip(self.i18n.t("target_app_tooltip"))
        self.combo_target_app.currentIndexChanged.connect(self._on_target_app_changed)
        tw_lay.addWidget(self.combo_target_app, stretch=1)

        self.btn_refresh_windows = QPushButton("")
        self.btn_refresh_windows.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh_windows.setIcon(make_flat_icon("refresh", "#A1A1AA", 12))
        self.btn_refresh_windows.setIconSize(QSize(12, 12))
        self.btn_refresh_windows.setFixedSize(28, 28)
        self.btn_refresh_windows.setToolTip(self.i18n.t("target_app_refresh"))
        self.btn_refresh_windows.setStyleSheet(
            """
            QPushButton {
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 0px;
            }
            QPushButton:hover {
                background-color: #202027;
                border-color: #32323D;
            }
            """
        )
        self.btn_refresh_windows.clicked.connect(self._refresh_target_windows)
        tw_lay.addWidget(self.btn_refresh_windows)

        cmd_row.addWidget(target_wrap, stretch=1)

        # Alan Seç Butonu (Kompakt ROI Boyutu Dahil)
        self.btn_select_roi = QPushButton(ui(f" Select Region {self.roi['width']}×{self.roi['height']}", f"  Alan Seç   {self.roi['width']}×{self.roi['height']}"))
        self.btn_select_roi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_roi.setIcon(make_flat_icon("target", "#D4D4D8", 13))
        self.btn_select_roi.setIconSize(QSize(13, 13))
        self.btn_select_roi.setMinimumHeight(38)
        self.btn_select_roi.setStyleSheet(
            """
            QPushButton {
                background-color: #141417;
                border: 1px solid #26262E;
                border-radius: 8px;
                color: #E4E4E7;
                padding: 0 13px;
                font-size: 8.8pt;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1D1D23;
                border-color: #3F3F4A;
                color: #FFFFFF;
            }
            """
        )
        self.btn_select_roi.clicked.connect(self.open_roi_selector)
        cmd_row.addWidget(self.btn_select_roi)

        # Wayland: sharing is kept for the session, so offer a way to pick another window or screen.
        self.btn_change_share = QPushButton(ui("Change Window", "Pencereyi Değiştir"))
        self.btn_change_share.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_change_share.setMinimumHeight(38)
        self.btn_change_share.setStyleSheet(self.btn_select_roi.styleSheet())
        self.btn_change_share.setToolTip(
            ui("Share a different window or screen", "Başka bir pencere veya ekran paylaşın")
        )
        self.btn_change_share.clicked.connect(self.change_shared_window)
        self.btn_change_share.setVisible(needs_screen_share())
        cmd_row.addWidget(self.btn_change_share)

        # Ana Yüksek Kontrastlı Düz Beyaz Başlat CTA (F8)
        self.btn_toggle = QPushButton()  # text set by _set_toggle_button_style
        self.btn_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle.setIcon(make_flat_icon("play", "#09090B", 12))
        self.btn_toggle.setIconSize(QSize(12, 12))
        self.btn_toggle.setMinimumHeight(38)
        self.btn_toggle.setMinimumWidth(124)
        self.btn_toggle.setEnabled(False)
        self._set_toggle_button_style(active=False)
        self.btn_toggle.clicked.connect(self.toggle_translation)
        cmd_row.addWidget(self.btn_toggle)

        page_main_lay.addLayout(cmd_row)

        # Geriye dönük uyumluluk gizli/senkron referansları
        self.lbl_roi_badge = QLabel(f"{self.roi['width']} × {self.roi['height']} px")
        self.lbl_scene_tag = QLabel(ui(f"Auto · {self.tuning.scan_fps} FPS", f"Otomatik · {self.tuning.scan_fps} FPS"))
        self.lbl_target_hint = QLabel("")

        # B) CANLI SİNEMA ÖNİZLEME SAHNESİ (Sıkı Hizalamalı Altyazı Pill'i ile)
        live_card = QFrame()
        live_card.setObjectName("stagePanel")
        live_lay = QVBoxLayout(live_card)
        live_lay.setContentsMargins(16, 14, 16, 16)
        live_lay.setSpacing(12)

        live_hdr = QHBoxLayout()
        live_hdr.setSpacing(8)
        lbl_live_title = QLabel(ui("LIVE PREVIEW", "CANLI ÖNİZLEME"))
        lbl_live_title.setStyleSheet(
            "color: #71717A; font-size: 7.4pt; font-weight: 700; letter-spacing: 0.7px;"
        )
        live_hdr.addWidget(lbl_live_title)

        self.lbl_toggle_desc = QLabel(ui("Tight Fit · Alt+Tab Protection", "Sıkı Hizalama · Alt+Tab Korumalı"))
        self.lbl_toggle_desc.setStyleSheet(
            "color: #A1A1AA; background-color: #1B1B20; border: none; border-radius: 4px; "
            "padding: 2px 8px; font-size: 7.5pt; font-weight: 500;"
        )
        live_hdr.addWidget(self.lbl_toggle_desc)
        live_hdr.addStretch(1)

        ghost_btn_css = (
            "QPushButton { background-color: #19191E; color: #D4D4D8; border: 1px solid #2A2A32; "
            "padding: 4px 10px; font-size: 8pt; font-weight: 600; border-radius: 6px; }"
            "QPushButton:hover { background-color: #23232A; border-color: #3F3F4A; color: #FFFFFF; }"
            "QPushButton:disabled { color: #52525B; border-color: #1E1E24; background-color: #121215; }"
        )

        self.btn_test = QPushButton()  # text set by _update_shortcut_labels
        self.btn_test.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_test.setIcon(make_flat_icon("preview", "#D4D4D8", 12))
        self.btn_test.setIconSize(QSize(12, 12))
        self.btn_test.setEnabled(False)
        self.btn_test.setStyleSheet(ghost_btn_css)
        self.btn_test.clicked.connect(self.run_sample_test)
        live_hdr.addWidget(self.btn_test)

        btn_copy = QPushButton(ui(" Copy", " Kopyala"))
        btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy.setIcon(make_flat_icon("copy", "#A1A1AA", 12))
        btn_copy.setIconSize(QSize(12, 12))
        btn_copy.setStyleSheet(ghost_btn_css)
        btn_copy.clicked.connect(self._copy_current_translation)
        live_hdr.addWidget(btn_copy)
        live_lay.addLayout(live_hdr)

        # İç Sinematik Sahne (Koyu Mat Zemin + Ortalanmış Sıkı Altyazı Pill'i)
        self.preview_box = QFrame()
        self.preview_box.setMinimumHeight(180)
        self.preview_box.setStyleSheet(
            """
            QFrame {
                background-color: #09090B;
                border: 1px solid #1E1E24;
                border-radius: 8px;
            }
            """
        )
        prev_v = QVBoxLayout(self.preview_box)
        prev_v.setContentsMargins(22, 22, 22, 22)
        prev_v.setSpacing(12)
        prev_v.addStretch(1)

        self.lbl_en_preview = QLabel(self._waiting_text())
        self._shown_waiting_text = self._waiting_text()
        self._update_shortcut_labels()
        self.lbl_en_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_en_preview.setWordWrap(True)
        prev_v.addWidget(self.lbl_en_preview)

        pill_row = QHBoxLayout()
        pill_row.addStretch(1)
        self.tight_preview_pill = QFrame()
        pill_lay = QHBoxLayout(self.tight_preview_pill)
        pill_lay.setContentsMargins(16, 8, 16, 8)
        self.lbl_tr_preview = QLabel(
            ui("Translation will appear here at the original subtitle size.", "Türkçe çeviri orijinal altyazı boyutunda burada görünür.")
        )
        self.lbl_tr_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_tr_preview.setWordWrap(True)
        pill_lay.addWidget(self.lbl_tr_preview)
        pill_row.addWidget(self.tight_preview_pill)
        pill_row.addStretch(1)
        prev_v.addLayout(pill_row)
        prev_v.addStretch(1)

        self.lbl_mini_en = self.lbl_en_preview
        self.lbl_mini_tr = self.lbl_tr_preview

        live_lay.addWidget(self.preview_box, stretch=1)
        page_main_lay.addWidget(live_card, stretch=1)

        # C) HIZLI GÖRÜNÜM KONTROL ŞERİDİ (Figma Frame 02 ile birebir)
        style_card = QFrame()
        style_card.setObjectName("studioPanel")
        style_lay = QVBoxLayout(style_card)
        style_lay.setContentsMargins(16, 13, 16, 13)
        style_lay.setSpacing(12)

        # Satır 1: Dairesel Renk Noktaları (Sol) & Yerleşim Segmenti (Sağ)
        ctrl_r1 = QHBoxLayout()
        ctrl_r1.setSpacing(10)

        lbl_col_title = QLabel(ui("Colour", "Renk"))
        lbl_col_title.setStyleSheet("color: #A1A1AA; font-size: 8.4pt; font-weight: 600;")
        ctrl_r1.addWidget(lbl_col_title)

        self._color_buttons: Dict[str, ColorDotSwatch] = {}
        color_presets = [
            ("#F59E0B", ui("Cinema Amber", "Sinema Amber")),
            ("#FAFAFA", ui("Pure White", "Saf Beyaz")),
            ("#38BDF8", ui("Ice Turquoise", "Buz Turkuaz")),
            ("#34D399", ui("Mint Green", "Nane Yeşili")),
        ]
        for hex_code, label_txt in color_presets:
            dot_btn = ColorDotSwatch(hex_code, tooltip=label_txt)
            dot_btn.clicked.connect(lambda checked=False, c=hex_code: self._select_color_swatch(c))
            self._color_buttons[hex_code] = dot_btn
            ctrl_r1.addWidget(dot_btn)

        ctrl_r1.addStretch(1)

        seg_frame = QFrame()
        seg_frame.setStyleSheet(
            "QFrame { background-color: #0E0E11; border: 1px solid #24242A; border-radius: 7px; }"
        )
        pos_row = QHBoxLayout(seg_frame)
        pos_row.setContentsMargins(3, 3, 3, 3)
        pos_row.setSpacing(2)
        self.btn_mode_cover = QPushButton(ui("Cover", "Üstünü Kapat"))
        self.btn_mode_cover.setCursor(Qt.CursorShape.PointingHandCursor)
        if not self.hw_profile.capture_exclude_supported:
            self.btn_mode_cover.setToolTip(
                ui("This operating system version doesn't support WDA_EXCLUDEFROMCAPTURE, so the 'Above' position is used to stop OCR reading its own overlay.", "Bu işletim sistemi sürümünde WDA_EXCLUDEFROMCAPTURE desteklenmediği için "
                "OCR döngüsünü önlemek adına 'Üstünde' konumu otomatik uygulanır.")
            )
        self.btn_mode_above = QPushButton(ui("Above", "Üstünde"))
        self.btn_mode_above.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_cover.clicked.connect(lambda: self._select_overlay_mode("cover"))
        self.btn_mode_above.clicked.connect(lambda: self._select_overlay_mode("above"))
        pos_row.addWidget(self.btn_mode_cover)
        pos_row.addWidget(self.btn_mode_above)
        ctrl_r1.addWidget(seg_frame)
        style_lay.addLayout(ctrl_r1)

        # Satır 2: İki Saç Teli Slider + Kompakt Anahtarlar
        ctrl_r2 = QHBoxLayout()
        ctrl_r2.setSpacing(14)

        self.lbl_font_cap = QLabel(ui("Size", "Boyut"))
        self.lbl_font_cap.setStyleSheet("color: #A1A1AA; font-size: 8.3pt; font-weight: 500;")
        ctrl_r2.addWidget(self.lbl_font_cap)

        self.slider_font = QSlider(Qt.Orientation.Horizontal)
        self.slider_font.setRange(14, 36)
        self.slider_font.setMinimumWidth(86)
        init_font_size = max(14, min(36, int(round(self.settings.get("font_size", 22)))))
        self.slider_font.setValue(init_font_size)
        self.slider_font.valueChanged.connect(self._on_appearance_changed)
        ctrl_r2.addWidget(self.slider_font, stretch=1)

        self.lbl_font_val = QLabel(f"{init_font_size} pt")
        self.lbl_font_val.setMinimumWidth(36)
        self.lbl_font_val.setStyleSheet("color: #FAFAFA; font-size: 8.3pt; font-weight: 700;")
        ctrl_r2.addWidget(self.lbl_font_val)

        lbl_alpha_cap = QLabel(ui("Opacity", "Opaklık"))
        lbl_alpha_cap.setStyleSheet("color: #A1A1AA; font-size: 8.3pt; font-weight: 500;")
        ctrl_r2.addWidget(lbl_alpha_cap)

        init_alpha = max(90, min(250, int(round(self.settings.get("bg_alpha", 225)))))
        self.slider_alpha = QSlider(Qt.Orientation.Horizontal)
        self.slider_alpha.setRange(90, 250)
        self.slider_alpha.setMinimumWidth(86)
        self.slider_alpha.setValue(init_alpha)
        self.slider_alpha.valueChanged.connect(self._on_appearance_changed)
        ctrl_r2.addWidget(self.slider_alpha, stretch=1)

        self.lbl_alpha_val = QLabel(ui(f"{int(init_alpha / 255 * 100)}%", f"%{int(init_alpha / 255 * 100)}"))
        self.lbl_alpha_val.setMinimumWidth(34)
        self.lbl_alpha_val.setStyleSheet("color: #FAFAFA; font-size: 8.3pt; font-weight: 700;")
        ctrl_r2.addWidget(self.lbl_alpha_val)

        self.chk_bilingual = FlatSwitch("EN + TR")
        self.chk_bilingual.setChecked(bool(self.settings.get("show_bilingual", False)))
        self.chk_bilingual.toggled.connect(self._on_appearance_changed)
        ctrl_r2.addWidget(self.chk_bilingual)

        self.chk_autofit = FlatSwitch(ui("Auto Fit", "Otomatik Sığdır"))
        self.chk_autofit.setChecked(bool(self.settings.get("auto_fit_font", True)))
        self.chk_autofit.toggled.connect(self._on_appearance_changed)
        ctrl_r2.addWidget(self.chk_autofit)

        style_lay.addLayout(ctrl_r2)
        page_main_lay.addWidget(style_card)

        self._refresh_target_windows()
        self.stack.addWidget(page_main)

        # ─────────────────────────────────────────────────────────────────────
        # SAYFA 1: GÖRÜNÜM STÜDYOSU (Dinamik Sıkı Hizalama & Ön Ayarlar)
        # ─────────────────────────────────────────────────────────────────────
        page_appear = QWidget()
        page_appear.setObjectName("appearPage")
        page_appear.setStyleSheet("QWidget#appearPage { background-color: #0A0A0C; }")
        app_lay = QVBoxLayout(page_appear)
        app_lay.setContentsMargins(22, 18, 22, 18)
        app_lay.setSpacing(14)

        app_hdr = QHBoxLayout()
        lbl_app_h = QLabel(ui("Appearance & Dynamic Alignment", "Görünüm & Dinamik Hizalama"))
        lbl_app_h.setStyleSheet("color: #FAFAFA; font-size: 13pt; font-weight: 700;")
        app_hdr.addWidget(lbl_app_h)
        app_hdr.addStretch(1)

        self.chk_guide = FlatSwitch(ui("Show alignment frame", "Hizalama çerçevesini göster"))
        self.chk_guide.setChecked(False)
        self.chk_guide.toggled.connect(self.overlay.set_guide_border)
        app_hdr.addWidget(self.chk_guide)
        self.chk_debug_ocr = FlatSwitch(ui("Show what OCR detects", "OCR'ın algıladığını göster"))
        self.chk_debug_ocr.setToolTip(
            ui(
                "Debug: marks each detected line (green kept, red dropped) with its text and score, beside the capture region.",
                "Hata ayıklama: algılanan her satırı (yeşil kabul, kırmızı elendi) metni ve skoruyla yakalama bölgesinin yanında gösterir.",
            )
        )
        self.chk_debug_ocr.setChecked(False)
        self.chk_debug_ocr.toggled.connect(self._on_debug_ocr_toggled)
        app_hdr.addWidget(self.chk_debug_ocr)
        app_lay.addLayout(app_hdr)

        # Dinamik Sıkı Hizalama Canlı Karşılaştırma Kartı (Figma Frame 04 uyarlaması)
        sim_card = QFrame()
        sim_card.setObjectName("studioPanel")
        sim_lay = QVBoxLayout(sim_card)
        sim_lay.setContentsMargins(16, 14, 16, 16)
        sim_lay.setSpacing(12)

        sim_lbl = QLabel(ui("PREVIEW: TIGHT FIT OVER THE ORIGINAL SUBTITLE", "ORİJİNAL ALTYAZI ÜZERİNE SIKI HİZALAMA ÖNİZLEMESİ"))
        sim_lbl.setStyleSheet(
            "color: #71717A; font-size: 7.4pt; font-weight: 700; letter-spacing: 0.7px;"
        )
        sim_lay.addWidget(sim_lbl)

        sim_row = QHBoxLayout()
        sim_row.setSpacing(12)

        def _make_sim_box(title_txt: str, sample_txt: str, caption_txt: str):
            box = QFrame()
            box.setStyleSheet(
                "QFrame { background-color: #0E0E11; border: 1px solid #222228; border-radius: 8px; }"
            )
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 10, 12, 12)
            bl.setSpacing(10)
            t = QLabel(title_txt)
            t.setStyleSheet("color: #A1A1AA; font-size: 8.2pt; font-weight: 600; border: none;")
            bl.addWidget(t)

            roi_sim = QFrame()
            roi_sim.setMinimumHeight(74)
            roi_sim.setStyleSheet(
                "QFrame { background-color: #09090B; border: 1px dashed #3A3424; border-radius: 6px; }"
            )
            rl = QHBoxLayout(roi_sim)
            rl.setContentsMargins(10, 10, 10, 10)
            rl.addStretch(1)
            pill = QLabel(sample_txt)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rl.addWidget(pill)
            rl.addStretch(1)
            bl.addWidget(roi_sim)

            c = QLabel(caption_txt)
            c.setWordWrap(True)
            c.setStyleSheet("color: #71717A; font-size: 7.8pt; border: none;")
            bl.addWidget(c)
            return box, pill

        sim_short_box, self._sim_short_pill = _make_sim_box(
            ui("1. Short Line · No Extra Space", "1. Kısa Replik · Sıfır Ekstra Alan"),
            ui("Wait!", "Bekle!"),
            ui("When the original word 'Wait!' is detected, only the word's own width is painted; the rest stays transparent.", "Orijinal 'Wait!' kelimesi algılandığında yalnızca kelimenin kendi genişliği boyanır; geri kalan alan şeffaf kalır."),
        )
        sim_long_box, self._sim_long_pill = _make_sim_box(
            ui("2. Long Translation · Controlled Growth", "2. Uzun Çeviri · Kontrollü Genişleme"),
            ui("Hold on a second, don't you dare move!", "Bir saniye bekle, sakın hareket etme!"),
            ui("When the translation is longer than the original, it fully covers the original and grows only as far as needed.", "Türkçe çeviri orijinal cümleden uzadığında orijinali %100 örterek yalnızca gerektiği kadar genişler."),
        )
        sim_row.addWidget(sim_short_box, stretch=1)
        sim_row.addWidget(sim_long_box, stretch=1)
        sim_lay.addLayout(sim_row)
        app_lay.addWidget(sim_card)

        # Hızlı Sinema Ön Ayarları Kartı
        preset_card = QFrame()
        preset_card.setObjectName("studioPanel")
        pr_lay = QVBoxLayout(preset_card)
        pr_lay.setContentsMargins(16, 14, 16, 14)
        pr_lay.setSpacing(10)
        lbl_pr = QLabel(ui("QUICK APPEARANCE PRESETS", "HIZLI GÖRÜNÜM ÖN AYARLARI"))
        lbl_pr.setStyleSheet(
            "color: #71717A; font-size: 7.4pt; font-weight: 700; letter-spacing: 0.7px;"
        )
        pr_lay.addWidget(lbl_pr)

        pr_row = QHBoxLayout()
        pr_row.setSpacing(10)
        presets = [
            (ui("Cinema Amber", "Sinema Amber"), "#F59E0B", 22, 225, False, True),
            (ui("Minimal White", "Minimal Beyaz"), "#FAFAFA", 21, 200, False, True),
            (ui("High Contrast", "Yüksek Kontrast"), "#38BDF8", 24, 245, False, True),
            (ui("Bilingual (EN+TR)", "Çift Dilli (EN+TR)"), "#F59E0B", 20, 235, True, True),
        ]
        for pname, pcol, psize, palpha, pbi, pauto in presets:
            pb = QPushButton(f" {pname}")
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setIcon(make_flat_icon("dot", pcol, 9))
            pb.setIconSize(QSize(9, 9))
            pb.setMinimumHeight(36)
            pb.clicked.connect(
                lambda checked=False, c=pcol, s=psize, a=palpha, bi=pbi, au=pauto: self._apply_style_preset(
                    c, s, a, bi, au
                )
            )
            pr_row.addWidget(pb, stretch=1)
        pr_lay.addLayout(pr_row)
        app_lay.addWidget(preset_card)
        app_lay.addStretch(1)

        self.stack.addWidget(page_appear)

        # ─────────────────────────────────────────────────────────────────────
        # SAYFA 2: DİYALOG GEÇMİŞİ
        # ─────────────────────────────────────────────────────────────────────
        page_hist_wrap = QWidget()
        page_hist_wrap.setObjectName("historyPage")
        page_hist_wrap.setStyleSheet("QWidget#historyPage { background-color: #0A0A0C; }")
        hw_lay = QVBoxLayout(page_hist_wrap)
        hw_lay.setContentsMargins(22, 18, 22, 18)
        hw_lay.setSpacing(12)

        hist_hdr = QHBoxLayout()
        hist_hdr.setSpacing(8)
        lbl_hist = QLabel(ui("Dialogue History", "Diyalog Geçmişi"))
        lbl_hist.setStyleSheet("color: #FAFAFA; font-size: 13pt; font-weight: 700;")
        hist_hdr.addWidget(lbl_hist)
        hist_hdr.addStretch(1)

        export_btn_css = (
            "QPushButton { background-color: #19191E; color: #D4D4D8; border: 1px solid #2A2A32; "
            "padding: 5px 11px; font-size: 8pt; font-weight: 600; border-radius: 6px; }"
            "QPushButton:hover { background-color: #23232A; color: #FFFFFF; border-color: #3F3F4A; }"
        )
        self.lbl_vocab_count = QLabel(
            self.i18n.t("vocab_status_label", count=len(self.vocab_notebook.list_cards()))
        )
        self.lbl_vocab_count.setStyleSheet(
            "color: #F59E0B; background-color: #19191E; border: 1px solid #2A2A32; "
            "padding: 4px 9px; font-size: 7.8pt; font-weight: 700; border-radius: 6px;"
        )
        hist_hdr.addWidget(self.lbl_vocab_count)

        self.btn_save_vocab = QPushButton(self.i18n.t("vocab_save_btn"))
        self.btn_save_vocab.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save_vocab.setStyleSheet(export_btn_css)
        self.btn_save_vocab.clicked.connect(self._save_selected_history_words)
        hist_hdr.addWidget(self.btn_save_vocab)

        btn_export_srt = QPushButton(ui("Export SRT", "SRT Dışa Aktar"))
        btn_export_srt.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_export_srt.setStyleSheet(export_btn_css)
        btn_export_srt.clicked.connect(self._export_history_srt)
        hist_hdr.addWidget(btn_export_srt)

        btn_export_anki = QPushButton("Anki CSV")
        btn_export_anki.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_export_anki.setStyleSheet(export_btn_css)
        btn_export_anki.clicked.connect(self._export_history_anki)
        hist_hdr.addWidget(btn_export_anki)

        self.btn_export_vocab_tsv = QPushButton(self.i18n.t("vocab_export_tsv_btn"))
        self.btn_export_vocab_tsv.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_vocab_tsv.setStyleSheet(export_btn_css)
        self.btn_export_vocab_tsv.clicked.connect(self._export_vocab_anki_tsv)
        hist_hdr.addWidget(self.btn_export_vocab_tsv)

        btn_clear_hist = QPushButton(ui("Clear", "Temizle"))
        btn_clear_hist.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear_hist.setStyleSheet(
            """
            QPushButton {
                background-color: #19191E;
                color: #A1A1AA;
                border: 1px solid #2A2A32;
                padding: 5px 11px;
                font-size: 8pt;
                font-weight: 600;
                border-radius: 6px;
            }
            QPushButton:hover {
                color: #F87171;
                border-color: #7F1D1D;
                background-color: #1F1215;
            }
            """
        )
        btn_clear_hist.clicked.connect(self._clear_history)
        hist_hdr.addWidget(btn_clear_hist)
        hw_lay.addLayout(hist_hdr)

        self.list_history = QListWidget()
        self.list_history.setWordWrap(True)
        self.list_history.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.list_history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_history.itemClicked.connect(self._on_history_item_clicked)
        hw_lay.addWidget(self.list_history, stretch=1)

        self.stack.addWidget(page_hist_wrap)

        # ─────────────────────────────────────────────────────────────────────
        # SAYFA 3: AYARLAR & TELEMETRİ (Figma Frame 03 ile birebir)
        # ─────────────────────────────────────────────────────────────────────
        page_settings_scroll = QScrollArea()
        page_settings_scroll.setWidgetResizable(True)
        page_settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        page_settings_scroll.setStyleSheet("QScrollArea { background: #0A0A0C; border: none; }")
        page_settings = QWidget()
        page_settings.setObjectName("settingsPage")
        page_settings.setStyleSheet("QWidget#settingsPage { background-color: #0A0A0C; }")
        settings_lay = QVBoxLayout(page_settings)
        settings_lay.setContentsMargins(22, 18, 20, 18)
        settings_lay.setSpacing(14)

        # Başlık + Donanım Özeti Rozeti
        set_hdr = QHBoxLayout()
        lbl_set_title = QLabel(ui("Settings & Telemetry", "Ayarlar & Telemetri"))
        lbl_set_title.setStyleSheet("color: #FAFAFA; font-size: 13pt; font-weight: 700;")
        set_hdr.addWidget(lbl_set_title)
        set_hdr.addStretch(1)

        self.hw_badge = QLabel(self._format_hw_badge_text())
        self.hw_badge.setToolTip(format_hardware_summary(self.hw_profile, self.tuning))
        self.hw_badge.setStyleSheet(
            "color: #A1A1AA; background-color: #141417; border: 1px solid #24242A; "
            "border-radius: 6px; padding: 4px 10px; font-size: 7.5pt; font-weight: 600;"
        )
        set_hdr.addWidget(self.hw_badge)
        settings_lay.addLayout(set_hdr)

        # 4 Telemetri Kartı
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)

        self.card_ocr = TelemetryCard(
            ui("OCR READ", "OCR OKUMA"),
            "FAST MASK",
            "— ms",
            ui(f"Frame Lock · {self.tuning.ocr_intra_threads}T", f"Kare Kilidi · {self.tuning.ocr_intra_threads}T"),
            "#FAFAFA",
            18,
        )
        self.card_nmt = TelemetryCard(
            ui(f"TRANSLATE ({self.translator.active_compute_type.upper()})", f"ÇEVİRİ ({self.translator.active_compute_type.upper()})"),
            f"{self.translator.cpu_threads}T",
            "— ms",
            "Opus-MT EN → TR",
            "#F59E0B",
            40,
        )
        self.card_total = TelemetryCard(
            ui("TOTAL", "TOPLAM"),
            "REAL-TIME",
            "— ms",
            ui("Target < 150 ms", "Hedef < 150 ms"),
            "#22C55E",
            50,
        )
        self.card_stats = TelemetryCard(
            ui("SESSION", "OTURUM"),
            f"{self.tuning.scan_fps} FPS",
            ui("0 Translations", "0 Çeviri"),
            ui(f"ROI {self.roi['width']}×{self.roi['height']} · 0%", f"ROI {self.roi['width']}×{self.roi['height']} · %0"),
            "#A1A1AA",
            10,
        )

        kpi_row.addWidget(self.card_ocr)
        kpi_row.addWidget(self.card_nmt)
        kpi_row.addWidget(self.card_total)
        kpi_row.addWidget(self.card_stats)
        settings_lay.addLayout(kpi_row)

        def _make_setting_row(label_text: str, widget: QWidget) -> QHBoxLayout:
            r = QHBoxLayout()
            r.setSpacing(12)
            lbl = QLabel(label_text)
            lbl.setStyleSheet("color: #D4D4D8; font-size: 8.6pt; font-weight: 500;")
            r.addWidget(lbl, stretch=1)
            widget.setMinimumWidth(360)
            r.addWidget(widget, stretch=2)
            return r

        # Kart 1: Algılama & Çeviri Motoru (Yatay Satırlı Düz Düzen)
        engine_card = QFrame()
        engine_card.setObjectName("studioPanel")
        eng_lay = QVBoxLayout(engine_card)
        eng_lay.setContentsMargins(16, 14, 16, 14)
        eng_lay.setSpacing(10)

        lbl_eng_title = QLabel(ui("DETECTION & TRANSLATION ENGINE", "ALGILAMA & ÇEVİRİ MOTORU"))
        lbl_eng_title.setStyleSheet(
            "color: #71717A; font-size: 7.4pt; font-weight: 700; letter-spacing: 0.7px;"
        )
        eng_lay.addWidget(lbl_eng_title)

        self.combo_ocr_mode = FlatComboBox()
        self.combo_ocr_mode.addItem(ui("Outline / Adaptive Mask — Games & TV (Recommended)", "Kontürlü / Adaptif Maske — Oyun & Dizi (Önerilen)"), "fast_mask")
        self.combo_ocr_mode.addItem(ui("Smart Hybrid — Games, TV & Light Backgrounds", "Akıllı Hibrit — Oyun, Dizi & Açık Zemin"), "hybrid")
        self.combo_ocr_mode.addItem(ui("Full Frame — General Video & Streams", "Tam Kare Okuma — Genel Video & Yayın"), "full_ocr")
        self.combo_ocr_mode.currentIndexChanged.connect(self._on_ocr_mode_changed)
        eng_lay.addLayout(_make_setting_row(ui("Subtitle Reading (OCR) Mode", "Altyazı Okuma (OCR) Modu"), self.combo_ocr_mode))

        self.combo_perf_profile = FlatComboBox()
        self.combo_perf_profile.addItem(ui("Auto — Best for This Computer (Recommended)", "Otomatik — Bilgisayara Göre En İyi (Önerilen)"), PROFILE_AUTO)
        self.combo_perf_profile.addItem(ui("Eco — Low CPU Use (15 FPS)", "Eko — Düşük İşlemci Kullanımı (15 FPS)"), PROFILE_ECO)
        self.combo_perf_profile.addItem(ui("Balanced — Standard Smoothness (24 FPS)", "Dengeli — Standart Akıcılık (24 FPS)"), PROFILE_BALANCED)
        self.combo_perf_profile.addItem(ui("Performance — Maximum Smoothness (30 FPS)", "Performans — Maksimum Akıcılık (30 FPS)"), PROFILE_PERFORMANCE)
        self.combo_perf_profile.currentIndexChanged.connect(self._on_perf_profile_changed)
        eng_lay.addLayout(_make_setting_row(ui("CPU Speed Profile", "İşlemci Hız Profili"), self.combo_perf_profile))

        self.combo_tr_backend = FlatComboBox()
        self.combo_tr_backend.addItem(self.i18n.t("backend_local"), BACKEND_LOCAL_CT2)
        self.combo_tr_backend.addItem(self.i18n.t("backend_ollama"), BACKEND_OLLAMA)
        self.combo_tr_backend.addItem(self.i18n.t("backend_gemini"), BACKEND_GEMINI)
        self.combo_tr_backend.addItem(self.i18n.t("backend_deepl"), BACKEND_DEEPL)
        self.combo_tr_backend.addItem(self.i18n.t("backend_openai"), BACKEND_OPENAI_COMPAT)
        saved_backend = self.settings.get("translation_backend", BACKEND_LOCAL_CT2)
        for i in range(self.combo_tr_backend.count()):
            if self.combo_tr_backend.itemData(i) == saved_backend:
                self.combo_tr_backend.setCurrentIndex(i)
                break
        self.combo_tr_backend.currentIndexChanged.connect(self._on_translation_backend_changed)
        eng_lay.addLayout(_make_setting_row(ui("Translation Layer", "Çeviri Katmanı"), self.combo_tr_backend))

        # Çeviri Dil Çifti (Multi-Language Pack)
        self.lang_pair_combo = FlatComboBox()
        self._refresh_lang_pair_combo()
        self.lang_pair_combo.currentIndexChanged.connect(self._on_lang_pair_changed)
        eng_lay.addLayout(_make_setting_row(self.i18n.t("lang_pair_title"), self.lang_pair_combo))

        self.lbl_lang_pair_hint = QLabel("")
        self.lbl_lang_pair_hint.setWordWrap(True)
        self.lbl_lang_pair_hint.setStyleSheet("color: #F59E0B; font-size: 7.8pt;")
        self.lbl_lang_pair_hint.setVisible(False)
        eng_lay.addWidget(self.lbl_lang_pair_hint)

        # Apple Silicon MPS Hızlandırma (Opsiyonel — Varsayılan: CPU / 0 MB VRAM)
        mps_supported = detect_mps_available()
        self.chk_mps_accel = FlatSwitch(self.i18n.t("mps_accel_label"))
        self.chk_mps_accel.setToolTip(self.i18n.t("mps_accel_tooltip"))
        self.chk_mps_accel.setChecked(
            mps_supported and str(self.settings.get("nmt_device", "cpu")).lower() == "mps"
        )
        self.chk_mps_accel.setEnabled(mps_supported)
        self.chk_mps_accel.toggled.connect(self._on_mps_accel_toggled)
        eng_lay.addWidget(self.chk_mps_accel)

        self.lbl_mps_note = QLabel(self.i18n.t("mps_accel_unavailable_note"))
        self.lbl_mps_note.setWordWrap(True)
        self.lbl_mps_note.setStyleSheet("color: #71717A; font-size: 7.6pt;")
        self.lbl_mps_note.setVisible(not mps_supported)
        eng_lay.addWidget(self.lbl_mps_note)

        # Harici / Ollama Bağlam Alanları (Yalnızca yerel dışı seçilince açılır)
        ai_grid = QGridLayout()
        ai_grid.setHorizontalSpacing(10)
        ai_grid.setVerticalSpacing(6)
        input_css = (
            "QLineEdit { background-color: #101013; border: 1px solid #2A2A32; "
            "border-radius: 7px; padding: 6px 10px; color: #F4F4F5; font-size: 8.4pt; }"
            "QLineEdit:focus { border: 1px solid #52525E; }"
        )
        self.edit_tr_endpoint = QLineEdit(self.settings.get("translation_endpoint", ""))
        self.edit_tr_endpoint.setPlaceholderText(self.i18n.t("backend_endpoint"))
        self.edit_tr_endpoint.setStyleSheet(input_css)
        self.edit_tr_endpoint.editingFinished.connect(self._on_translation_backend_changed)
        ai_grid.addWidget(self.edit_tr_endpoint, 0, 0)

        self.edit_tr_model = QLineEdit(self.settings.get("translation_model", ""))
        self.edit_tr_model.setPlaceholderText(self.i18n.t("backend_model"))
        self.edit_tr_model.setStyleSheet(input_css)
        self.edit_tr_model.editingFinished.connect(self._on_translation_backend_changed)
        ai_grid.addWidget(self.edit_tr_model, 0, 1)

        self.edit_tr_apikey = QLineEdit(self.settings.get("translation_api_key", ""))
        self.edit_tr_apikey.setPlaceholderText(self.i18n.t("backend_apikey"))
        self.edit_tr_apikey.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit_tr_apikey.setStyleSheet(input_css)
        self.edit_tr_apikey.editingFinished.connect(self._on_translation_backend_changed)
        ai_grid.addWidget(self.edit_tr_apikey, 1, 0)

        self.btn_test_backend = QPushButton(self.i18n.t("backend_test_btn"))
        self.btn_test_backend.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_test_backend.setMinimumHeight(30)
        self.btn_test_backend.clicked.connect(self._on_test_translation_backend)
        ai_grid.addWidget(self.btn_test_backend, 1, 1)
        eng_lay.addLayout(ai_grid)

        # Giriş Kaynağı (OCR vs Whisper Ses)
        src_wrap = QWidget()
        src_row = QHBoxLayout(src_wrap)
        src_row.setContentsMargins(0, 0, 0, 0)
        src_row.setSpacing(8)
        self.combo_input_source = FlatComboBox()
        self.combo_input_source.addItem(self.i18n.t("source_ocr"), "ocr")
        self.combo_input_source.addItem(self.i18n.t("source_audio"), "audio")
        saved_src = self.settings.get("input_source", "ocr")
        for i in range(self.combo_input_source.count()):
            if self.combo_input_source.itemData(i) == saved_src:
                self.combo_input_source.setCurrentIndex(i)
                break
        self.combo_input_source.currentIndexChanged.connect(lambda _: self._save_settings())
        src_row.addWidget(self.combo_input_source, stretch=2)

        self.combo_whisper_model = FlatComboBox()
        for wm in ("tiny.en", "base.en", "small.en"):
            self.combo_whisper_model.addItem(f"Whisper {wm}", wm)
        saved_wm = self.settings.get("whisper_model", "tiny.en")
        for i in range(self.combo_whisper_model.count()):
            if self.combo_whisper_model.itemData(i) == saved_wm:
                self.combo_whisper_model.setCurrentIndex(i)
                break
        self.combo_whisper_model.currentIndexChanged.connect(lambda _: self._save_settings())
        src_row.addWidget(self.combo_whisper_model, stretch=1)
        eng_lay.addLayout(_make_setting_row(ui("Input Source", "Giriş Kaynağı"), src_wrap))

        audio_caps = detect_audio_capabilities()
        lbl_audio_status = QLabel(
            self.i18n.t("audio_ready") if audio_caps.is_ready else self.i18n.t("audio_missing")
        )
        lbl_audio_status.setWordWrap(True)
        lbl_audio_status.setStyleSheet(
            f"color: {'#22C55E' if audio_caps.is_ready else '#71717A'}; font-size: 7.8pt;"
        )
        eng_lay.addWidget(lbl_audio_status)

        settings_lay.addWidget(engine_card)

        # Narration card
        narr_card = QFrame()
        narr_card.setObjectName("studioPanel")
        narr_lay = QVBoxLayout(narr_card)
        narr_lay.setContentsMargins(16, 14, 16, 14)
        narr_lay.setSpacing(10)

        lbl_narr_title = QLabel(ui("NARRATION", "SESLENDİRME"))
        lbl_narr_title.setStyleSheet(
            "color: #71717A; font-size: 7.4pt; font-weight: 700; letter-spacing: 0.7px;"
        )
        narr_lay.addWidget(lbl_narr_title)

        self.chk_narrate = FlatSwitch(ui("Narrate", "Seslendir"))
        self.chk_narrate.setToolTip(
            self._narration_problem
            or ui("Reads the original English subtitle aloud without translating it. Screen reading (OCR) mode only.", "Orijinal İngilizce altyazıyı çevirmeden sesli okur. Yalnızca ekran okuma (OCR) modunda çalışır.")
        )
        self.chk_narrate.setEnabled(self.narrator is not None)
        self.chk_narrate.setChecked(self.narrator is not None and bool(self.settings.get("narrate", False)))
        self.chk_narrate.toggled.connect(self._on_narrate_toggled)
        narr_lay.addWidget(self.chk_narrate)

        self.combo_voice = FlatComboBox()
        for voice in self._voices:
            self.combo_voice.addItem(voice_label(voice), voice)
        if self._voice:
            self.combo_voice.setCurrentIndex(self.combo_voice.findData(self._voice))
        self.combo_voice.setEnabled(bool(self._voices))
        self.combo_voice.currentIndexChanged.connect(self._on_voice_changed)
        # `activated` is the user's own choice, so profiles and startup stay silent.
        self.combo_voice.activated.connect(lambda _index: self._preview_voice(None))
        voice_wrap = QWidget()
        voice_lay = QHBoxLayout(voice_wrap)
        voice_lay.setContentsMargins(0, 0, 0, 0)
        voice_lay.setSpacing(6)
        voice_lay.addWidget(self.combo_voice, stretch=1)
        self.btn_preview_voice = self._make_preview_button(
            ui("Preview the narrator voice", "Anlatıcı sesini dinle"), None
        )
        voice_lay.addWidget(self.btn_preview_voice)
        narr_lay.addLayout(_make_setting_row(ui("Narrator Voice", "Anlatıcı Sesi"), voice_wrap))

        self.chk_dialogue_panel = FlatSwitch(ui("Chat log mode", "Sohbet günlüğü modu"))
        self.chk_dialogue_panel.setToolTip(
            ui("For games that keep older dialogue on screen. Narrates only new text; choose below what else "
               "is read. Made for Esoteric Ebb; use with Full Frame reading.",
               "Eski diyalogları ekranda tutan oyunlar için. Yalnızca yeni metni okur; başka nelerin "
               "okunacağını aşağıdan seçin. Esoteric Ebb için hazırlandı; Tam Kare Okuma ile kullanın.")
        )
        self.chk_dialogue_panel.setChecked(bool(self.settings.get("dialogue_panel", False)))
        self._apply_dialogue_panel(self.chk_dialogue_panel.isChecked())
        self.chk_dialogue_panel.toggled.connect(self._on_dialogue_panel_toggled)
        narr_lay.addWidget(self.chk_dialogue_panel)

        # What chat log mode reads besides dialogue and descriptions
        saved_read = self.settings.get("chat_log_read")
        if not isinstance(saved_read, list):
            saved_read = list(READ_DEFAULT)
        self.chk_separate_voices = FlatSwitch(
            ui("Use different voices for different text types", "Farklı metin türleri için farklı sesler kullan")
        )
        self.chk_separate_voices.setChecked(bool(self.settings.get("separate_voices", False)))
        self.chk_separate_voices.setEnabled(self.chk_dialogue_panel.isChecked() and bool(self._voices))
        narr_lay.addWidget(self.chk_separate_voices)
        lbl_chat_read = QLabel(ui("In chat log mode, also read:", "Sohbet günlüğü modunda şunları da oku:"))
        lbl_chat_read.setStyleSheet("color: #71717A; font-size: 7.8pt; font-weight: 600;")
        narr_lay.addWidget(lbl_chat_read)
        read_grid = QGridLayout()
        read_grid.setContentsMargins(18, 0, 0, 0)
        read_grid.setHorizontalSpacing(24)
        read_grid.setVerticalSpacing(8)
        read_grid.setColumnStretch(1, 1)
        read_labels = {
            "names": ui("Speaker names", "Konuşmacı adları"),
            "checks": ui("Skill checks and dice results", "Beceri kontrolleri ve zar sonuçları"),
            "buttons": ui("Buttons, such as Continue", "Devam gibi düğmeler"),
            "choices": ui("Player choices", "Oyuncu seçenekleri"),
            "reply": ui("My selected reply", "Seçtiğim yanıt"),
        }
        self._chat_read_switches: Dict[str, FlatSwitch] = {}
        for index, key in enumerate(READ_OPTIONS):
            switch = FlatSwitch(read_labels[key])
            switch.setChecked(key in saved_read)
            switch.setEnabled(self.chk_dialogue_panel.isChecked())
            switch.toggled.connect(self._on_chat_read_changed)
            self._chat_read_switches[key] = switch
            read_grid.addWidget(switch, index, 0)
            read_grid.setRowMinimumHeight(index, 32)  # rows don't move when voice menus appear
        narr_lay.addLayout(read_grid)
        self._apply_chat_read()

        saved_voices = self.settings.get("chat_log_voices")
        if not isinstance(saved_voices, dict):
            saved_voices = {}
        voice_rows = {
            "names": ui("Voice for speaker names", "Konuşmacı adlarının sesi"),
            "checks": ui("Voice for skill checks and their text", "Beceri kontrolleri ve metinlerinin sesi"),
            "buttons": ui("Voice for buttons", "Düğmelerin sesi"),
            "choices": ui("Voice for player choices", "Oyuncu seçeneklerinin sesi"),
            "reply": ui("Voice for my selected reply", "Seçtiğim yanıtın sesi"),
        }
        self._chat_voice_combos: Dict[str, FlatComboBox] = {}
        self._chat_preview_buttons: Dict[str, QPushButton] = {}
        for row, key in enumerate(READ_OPTIONS):
            combo = FlatComboBox()
            combo.setAccessibleName(voice_rows[key])
            combo.setToolTip(voice_rows[key])
            combo.addItem(ui("Same as narrator", "Anlatıcıyla aynı"), None)
            for voice in self._voices:
                combo.addItem(voice_label(voice), voice)
            combo.setCurrentIndex(max(0, combo.findData(saved_voices.get(key))))
            combo.setEnabled(self.chk_dialogue_panel.isChecked() and bool(self._voices))
            combo.currentIndexChanged.connect(self._on_chat_voice_changed)
            combo.activated.connect(lambda _index, k=key: self._preview_voice(k))
            self._chat_voice_combos[key] = combo
            read_grid.addWidget(combo, row, 1)
            button = self._make_preview_button(f'{ui("Preview", "Dinle")}: {read_labels[key]}', key)
            button.setEnabled(combo.isEnabled())
            self._chat_preview_buttons[key] = button
            read_grid.addWidget(button, row, 2)
        self._build_cast_controls(narr_lay, _make_setting_row)
        self.chk_separate_voices.toggled.connect(self._on_chat_voice_changed)
        self._apply_chat_voices()

        settings_lay.addWidget(narr_card)

        # Kart 2: Profiller, Sözlük, Kısayollar & Araçlar
        prof_card = QFrame()
        prof_card.setObjectName("studioPanel")
        prof_lay = QVBoxLayout(prof_card)
        prof_lay.setContentsMargins(16, 14, 16, 14)
        prof_lay.setSpacing(10)

        lbl_prof_title = QLabel(ui("PROFILES, GLOSSARY & TOOLS", "PROFİLLER, SÖZLÜK & ARAÇLAR"))
        lbl_prof_title.setStyleSheet(
            "color: #71717A; font-size: 7.4pt; font-weight: 700; letter-spacing: 0.7px;"
        )
        prof_lay.addWidget(lbl_prof_title)

        prof_wrap = QWidget()
        prof_row = QHBoxLayout(prof_wrap)
        prof_row.setContentsMargins(0, 0, 0, 0)
        prof_row.setSpacing(6)
        self.combo_profile = FlatComboBox()
        self._refresh_profile_combo()
        self.combo_profile.currentIndexChanged.connect(self._on_profile_selected)
        prof_row.addWidget(self.combo_profile, stretch=1)

        btn_save_prof = QPushButton(ui("Save", "Kaydet"))
        btn_save_prof.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save_prof.setMinimumHeight(30)
        btn_save_prof.clicked.connect(self._on_save_profile_clicked)
        prof_row.addWidget(btn_save_prof)

        btn_del_prof = QPushButton(ui("Delete", "Sil"))
        btn_del_prof.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_del_prof.setMinimumHeight(30)
        btn_del_prof.clicked.connect(self._on_delete_profile_clicked)
        prof_row.addWidget(btn_del_prof)
        prof_lay.addLayout(_make_setting_row(ui("Active Game Profile", "Aktif Oyun Profili"), prof_wrap))

        glossary_wrap = QWidget()
        glossary_row = QHBoxLayout(glossary_wrap)
        glossary_row.setContentsMargins(0, 0, 0, 0)
        glossary_row.setSpacing(6)
        self.combo_glossary_pack = FlatComboBox()
        self._refresh_glossary_combo()
        self.combo_glossary_pack.currentIndexChanged.connect(self._on_glossary_pack_changed)
        glossary_row.addWidget(self.combo_glossary_pack, stretch=1)

        self.btn_glossary_hub = QPushButton(self.i18n.t("glossary_hub_btn"))
        self.btn_glossary_hub.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_glossary_hub.setMinimumHeight(30)
        self.btn_glossary_hub.clicked.connect(self._open_glossary_hub_dialog)
        glossary_row.addWidget(self.btn_glossary_hub)
        prof_lay.addLayout(_make_setting_row(ui("Custom Term Glossary (JSON)", "Özel Terim Sözlüğü (JSON)"), glossary_wrap))

        tools_row = QHBoxLayout()
        tools_row.setSpacing(10)

        self.btn_benchmark = QPushButton(ui(" Hardware Speed Test (Benchmark)", "  Donanım Hız Testi (Benchmark)"))
        self.btn_benchmark.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_benchmark.setIcon(make_flat_icon("gauge", "#D4D4D8", 13))
        self.btn_benchmark.setIconSize(QSize(13, 13))
        self.btn_benchmark.setMinimumHeight(35)
        self.btn_benchmark.setEnabled(False)
        self.btn_benchmark.clicked.connect(self.run_benchmark_suite)
        tools_row.addWidget(self.btn_benchmark, stretch=1)

        self.btn_manage = QPushButton(ui(" Components && Uninstall Manager", "  Bileşenler && Kaldırma Yöneticisi"))
        self.btn_manage.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_manage.setIcon(make_flat_icon("manage", "#D4D4D8", 13))
        self.btn_manage.setIconSize(QSize(13, 13))
        self.btn_manage.setMinimumHeight(35)
        self.btn_manage.clicked.connect(self.open_component_manager)
        tools_row.addWidget(self.btn_manage, stretch=1)
        prof_lay.addLayout(tools_row)

        settings_lay.addWidget(prof_card)

        # Kart 3: Kısayollar, Dil & Güncellemeler
        meta_card = QFrame()
        meta_card.setObjectName("studioPanel")
        meta_lay = QVBoxLayout(meta_card)
        meta_lay.setContentsMargins(16, 14, 16, 14)
        meta_lay.setSpacing(10)

        lbl_meta_title = QLabel(ui("SHORTCUTS, LANGUAGE & SYSTEM", "KISAYOLLAR, DİL & SİSTEM"))
        lbl_meta_title.setStyleSheet(
            "color: #71717A; font-size: 7.4pt; font-weight: 700; letter-spacing: 0.7px;"
        )
        meta_lay.addWidget(lbl_meta_title)

        hk_grid = QGridLayout()
        hk_grid.setHorizontalSpacing(10)
        hk_grid.setVerticalSpacing(4)
        hk_labels = [(ui("Select Region", "Alan Seç"), "roi"), (ui("Start / Stop", "Başlat / Durdur"), "toggle"), (ui("Sample Scene", "Örnek Sahne"), "sample")]
        self._hk_combos: Dict[str, FlatComboBox] = {}
        for col_idx, (lbl_txt, hk_key) in enumerate(hk_labels):
            lbl_hk = QLabel(lbl_txt)
            lbl_hk.setStyleSheet("color: #71717A; font-size: 7.8pt; font-weight: 600;")
            hk_grid.addWidget(lbl_hk, 0, col_idx)
            cb = FlatComboBox()
            for fn_key in VK_FUNCTION_KEYS:
                cb.addItem(fn_key, fn_key)
            cur_val = self._hotkeys.get(hk_key, "F7")
            idx_val = cb.findData(cur_val)
            if idx_val >= 0:
                cb.setCurrentIndex(idx_val)
            cb.currentIndexChanged.connect(self._on_hotkeys_changed)
            self._hk_combos[hk_key] = cb
            hk_grid.addWidget(cb, 1, col_idx)
        meta_lay.addLayout(hk_grid)

        self.combo_ui_lang = FlatComboBox()
        self.combo_ui_lang.addItem("Türkçe (TR)", "tr")
        self.combo_ui_lang.addItem("English (EN)", "en")
        for i in range(self.combo_ui_lang.count()):
            if self.combo_ui_lang.itemData(i) == self.i18n.lang:
                self.combo_ui_lang.setCurrentIndex(i)
                break
        self.combo_ui_lang.currentIndexChanged.connect(self._on_ui_language_changed)
        meta_lay.addLayout(_make_setting_row(self.i18n.t("ui_language"), self.combo_ui_lang))

        extra_toggles = QHBoxLayout()
        extra_toggles.setSpacing(16)
        self.chk_auto_profile = FlatSwitch(
            ui("Switch profile when its game starts", "Oyunu başlayınca profili değiştir")
            if sys.platform.startswith("linux")
            else ui("Switch profile based on the active app", "Aktif uygulamaya göre profil değiştir")
        )
        self.chk_auto_profile.setChecked(bool(self.settings.get("auto_switch_profiles", False)))
        self.chk_auto_profile.toggled.connect(self._on_auto_profile_toggled)
        extra_toggles.addWidget(self.chk_auto_profile)

        self.chk_minimize_tray = FlatSwitch(ui("Minimise to system tray", "Sistem tepsisine küçült"))
        self.chk_minimize_tray.setChecked(bool(self.settings.get("minimize_to_tray", False)))
        self.chk_minimize_tray.toggled.connect(lambda _: self._save_settings())
        extra_toggles.addWidget(self.chk_minimize_tray)

        self.chk_auto_update = FlatSwitch(ui("Automatic updates", "Otomatik güncelleme"))
        self.chk_auto_update.setChecked(bool(self.settings.get("check_updates_on_startup", False)))
        self.chk_auto_update.toggled.connect(lambda _: self._save_settings())
        extra_toggles.addWidget(self.chk_auto_update)
        extra_toggles.addStretch(1)
        meta_lay.addLayout(extra_toggles)

        upd_row = QHBoxLayout()
        upd_row.setSpacing(8)
        self.lbl_update_status = QLabel(f"SubVision v{APP_VERSION}")
        self.lbl_update_status.setStyleSheet("color: #71717A; font-size: 8pt;")
        upd_row.addWidget(self.lbl_update_status, stretch=1)

        self.btn_check_update = QPushButton(self.i18n.t("updates_check_btn"))
        self.btn_check_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_update.setMinimumHeight(28)
        self.btn_check_update.clicked.connect(lambda: self.check_for_updates_async(silent=False))
        upd_row.addWidget(self.btn_check_update)

        self.btn_open_release = QPushButton(self.i18n.t("updates_download"))
        self.btn_open_release.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_release.setMinimumHeight(28)
        self.btn_open_release.setVisible(False)
        self.btn_open_release.clicked.connect(self._start_auto_update)
        upd_row.addWidget(self.btn_open_release)
        meta_lay.addLayout(upd_row)

        settings_lay.addWidget(meta_card)

        self._sync_backend_inputs_visibility()
        settings_lay.addStretch(1)
        page_settings_scroll.setWidget(page_settings)
        self.stack.addWidget(page_settings_scroll)

        self._switch_tab(0)

    def _switch_tab(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        tabs = (
            self.btn_tab_main,
            self.btn_tab_appearance,
            self.btn_tab_history,
            self.btn_tab_settings,
        )
        for i, btn in enumerate(tabs):
            btn.set_active(i == index)

    def _set_engine_status(
        self,
        text: str,
        dot_hex: str,
        studio_badge: str = "",
        studio_badge_kind: str = "muted",
    ) -> None:
        self.lbl_model_status.setText(text)
        if hasattr(self, "_status_dot"):
            self._status_dot.setStyleSheet(
                f"background-color: {dot_hex}; border-radius: 3px; border: none;"
            )
        if hasattr(self, "btn_tab_main"):
            self.btn_tab_main.set_badge(studio_badge, kind=studio_badge_kind)
        if hasattr(self, "lbl_engine_meta"):
            ctype = self.translator.active_compute_type.upper()
            self.lbl_engine_meta.setText(f"{ctype} · {self.tuning.scan_fps} FPS · 0 MB VRAM")

    def _apply_style_preset(
        self, color_hex: str, font_pt: int, bg_alpha: int, bilingual: bool, autofit: bool
    ) -> None:
        self._selected_color = color_hex
        self.slider_font.blockSignals(True)
        self.slider_alpha.blockSignals(True)
        self.chk_bilingual.blockSignals(True)
        self.chk_autofit.blockSignals(True)
        self.slider_font.setValue(int(font_pt))
        self.slider_alpha.setValue(int(bg_alpha))
        self.chk_bilingual.setChecked(bool(bilingual))
        self.chk_autofit.setChecked(bool(autofit))
        self.slider_font.blockSignals(False)
        self.slider_alpha.blockSignals(False)
        self.chk_bilingual.blockSignals(False)
        self.chk_autofit.blockSignals(False)
        self._on_appearance_changed()

    def _clear_history(self) -> None:
        self.list_history.clear()
        self._history_entries.clear()
        self._session_start_ts = time.monotonic()
        self.btn_tab_history.setText(ui("History", "Geçmiş"))

    def _export_history_srt(self) -> None:
        if not self._history_entries:
            QMessageBox.information(self, ui("Export SRT", "SRT Dışa Aktar"), ui("There's no translation history to export yet.", "Dışa aktarılacak çeviri geçmişi henüz yok."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, ui("Save as SRT Subtitles", "SRT Altyazı Olarak Kaydet"), "subvision_subtitles.srt", "SubRip (*.srt)"
        )
        if not path:
            return
        count = export_history_to_srt(
            self._history_entries,
            path,
            bilingual=self.chk_bilingual.isChecked(),
        )
        QMessageBox.information(self, ui("Export SRT", "SRT Dışa Aktar"), ui(f"Saved {count} subtitle lines:\n{path}", f"{count} altyazı satırı kaydedildi:\n{path}"))

    def _export_history_anki(self) -> None:
        if not self._history_entries:
            QMessageBox.information(self, "Anki CSV", ui("There's no translation history to export yet.", "Dışa aktarılacak çeviri geçmişi henüz yok."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, ui("Save as Anki Flashcard CSV", "Anki Flashcard CSV Olarak Kaydet"), "subvision_anki.csv", "CSV (*.csv)"
        )
        if not path:
            return
        count = export_history_to_anki_csv(self._history_entries, path)
        QMessageBox.information(self, "Anki CSV", ui(f"Saved {count} cards:\n{path}", f"{count} kart kaydedildi:\n{path}"))

    def _refresh_vocab_status(self) -> None:
        if hasattr(self, "lbl_vocab_count"):
            total = len(self.vocab_notebook.list_cards())
            self.lbl_vocab_count.setText(self.i18n.t("vocab_status_label", count=total))

    def _save_selected_history_words(self, silent: bool = False) -> int:
        entry: Optional[HistoryEntry] = None
        if hasattr(self, "list_history"):
            cur_item = self.list_history.currentItem()
            if cur_item is not None:
                data = cur_item.data(Qt.ItemDataRole.UserRole + 1)
                if isinstance(data, HistoryEntry):
                    entry = data
        if entry is None and self._history_entries:
            entry = self._history_entries[-1]

        if entry is None:
            if not silent:
                QMessageBox.information(
                    self,
                    self.i18n.t("vocab_save_btn"),
                    self.i18n.t("vocab_empty_history"),
                )
            return 0

        words = extract_study_words(entry.en_text)
        if not words:
            if not silent:
                QMessageBox.information(
                    self,
                    self.i18n.t("vocab_save_btn"),
                    self.i18n.t("vocab_no_words"),
                )
            return 0

        source_label = ""
        if self._target_window and self._target_window.process_name:
            source_label = self._target_window.process_name
        elif hasattr(self, "combo_profile") and self.combo_profile.currentData():
            source_label = str(self.combo_profile.currentData())

        added_cards = self.vocab_notebook.add_cards_batch(
            words=words,
            translation=entry.tr_text,
            context_en=entry.en_text,
            context_tr=entry.tr_text,
            source=source_label,
        )
        added = len(added_cards)

        self._refresh_vocab_status()
        if not silent:
            QMessageBox.information(
                self,
                self.i18n.t("vocab_save_btn"),
                self.i18n.t(
                    "vocab_saved_msg",
                    added=added,
                    total=len(self.vocab_notebook.list_cards()),
                ),
            )
        return added

    def _export_vocab_anki_tsv(self) -> None:
        cards = self.vocab_notebook.list_cards()
        if not cards:
            QMessageBox.information(
                self,
                self.i18n.t("vocab_export_tsv_btn"),
                self.i18n.t("vocab_empty_notebook"),
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            self.i18n.t("vocab_export_tsv_btn"),
            "subvision_vocab_anki.tsv",
            "Anki TSV (*.tsv);;All Files (*)",
        )
        if not path:
            return
        count = self.vocab_notebook.export_anki_tsv(path)
        QMessageBox.information(
            self,
            self.i18n.t("vocab_export_tsv_btn"),
            self.i18n.t("vocab_export_ok", count=count, path=path),
        )

    def _set_toggle_button_style(self, active: bool) -> None:
        hk = self._hotkeys.get("toggle", "F8")
        if active:
            self.btn_toggle.setIcon(make_flat_icon("stop", "#FFFFFF", 11))
            self.btn_toggle.setText(ui(f" Stop {hk}", f"  Durdur   {hk}"))
            self.btn_toggle.setStyleSheet(
                """
                QPushButton {
                    background-color: #E11D48;
                    border: 1px solid #E11D48;
                    border-radius: 8px;
                    color: #FFFFFF;
                    padding: 0 16px;
                    font-size: 9pt;
                    font-weight: 700;
                }
                QPushButton:hover {
                    background-color: #BE123C;
                    border-color: #BE123C;
                }
                """
            )
        else:
            self.btn_toggle.setIcon(make_flat_icon("play", "#09090B", 11))
            self.btn_toggle.setText(ui(f" Start {hk}", f"  Başlat   {hk}"))
            self.btn_toggle.setStyleSheet(
                """
                QPushButton {
                    background-color: #FAFAFA;
                    border: 1px solid #FAFAFA;
                    border-radius: 8px;
                    color: #09090B;
                    padding: 0 16px;
                    font-size: 9pt;
                    font-weight: 700;
                }
                QPushButton:hover {
                    background-color: #E4E4E7;
                    border-color: #E4E4E7;
                    color: #09090B;
                }
                QPushButton:pressed {
                    background-color: #D4D4D8;
                }
                QPushButton:disabled {
                    background-color: #1A1A20;
                    border-color: #24242A;
                    color: #52525B;
                }
                """
            )

    def _select_color_swatch(self, hex_code: str) -> None:
        self._selected_color = hex_code
        self._on_appearance_changed()

    def _select_overlay_mode(self, mode: str) -> None:
        self._selected_overlay_mode = mode
        self._on_appearance_changed()

    def _update_designer_button_styles(self) -> None:
        active_pos_css = (
            "QPushButton { background-color: #25252C; border: 1px solid #35353F; border-radius: 5px; "
            "color: #FAFAFA; padding: 5px 11px; font-size: 8.1pt; font-weight: 600; }"
        )
        idle_pos_css = (
            "QPushButton { background-color: transparent; border: 1px solid transparent; border-radius: 5px; "
            "color: #71717A; padding: 5px 11px; font-size: 8.1pt; font-weight: 500; } "
            "QPushButton:hover { color: #E4E4E7; background-color: #1B1B21; }"
        )
        self.btn_mode_cover.setStyleSheet(
            active_pos_css if self._selected_overlay_mode == "cover" else idle_pos_css
        )
        self.btn_mode_above.setStyleSheet(
            active_pos_css if self._selected_overlay_mode == "above" else idle_pos_css
        )

        for hex_code, btn in self._color_buttons.items():
            btn.set_selected(hex_code == self._selected_color)

    def _apply_saved_appearance(self) -> None:
        legacy_color_map = {
            "#FACC15": "#F59E0B",
            "#FFFFFF": "#FAFAFA",
            "#4ADE80": "#34D399",
        }
        raw_color = str(self.settings.get("text_color", "#F59E0B")).upper()
        self._selected_color = legacy_color_map.get(raw_color, raw_color)
        if self._selected_color not in self._color_buttons:
            self._selected_color = "#F59E0B"

        default_overlay = "cover" if self.hw_profile.capture_exclude_supported else "above"
        self._selected_overlay_mode = self.settings.get("overlay_mode", default_overlay)

        saved_perf = self.settings.get("performance_profile", PROFILE_AUTO)
        self.combo_perf_profile.blockSignals(True)
        idx_p = self.combo_perf_profile.findData(saved_perf)
        if idx_p >= 0:
            self.combo_perf_profile.setCurrentIndex(idx_p)
        self.combo_perf_profile.blockSignals(False)

        saved_ocr = self.settings.get("ocr_mode", self.tuning.default_ocr_mode)
        self.combo_ocr_mode.blockSignals(True)
        idx_o = self.combo_ocr_mode.findData(saved_ocr)
        if idx_o >= 0:
            self.combo_ocr_mode.setCurrentIndex(idx_o)
        self.combo_ocr_mode.blockSignals(False)
        self._sync_ocr_badge(saved_ocr)

        self._on_appearance_changed()

    def _sync_ocr_badge(self, mode: str) -> None:
        badge_map = {
            "hybrid": "HYBRID",
            "fast_mask": "FAST MASK",
            "full_ocr": "FULL OCR",
        }
        self.card_ocr.set_metric(
            self.card_ocr.lbl_val.text(),
            badge_text=badge_map.get(mode, "HYBRID"),
        )

    def _on_perf_profile_changed(self) -> None:
        selected_profile = self.combo_perf_profile.currentData() or PROFILE_AUTO
        self.tuning = compute_runtime_tuning(self.hw_profile, selected_profile)
        self.ocr_engine.apply_tuning(self.tuning)

        try:
            self.translator.set_cpu_threads(self.tuning.nmt_threads)
        except Exception:
            pass

        if self.worker and self.worker.running:
            self.worker.update_timing(
                self.tuning.scan_interval_sec, self.tuning.idle_scan_interval_sec
            )
            self._set_engine_status(
                ui(f"Live ({self.tuning.scan_fps} FPS)", f"Canlı Aktif ({self.tuning.scan_fps} FPS)"),
                "#22C55E",
                studio_badge=ui("LIVE", "CANLI"),
                studio_badge_kind="live",
            )
        else:
            ctype = self.translator.active_compute_type.upper()
            if hasattr(self, "lbl_engine_meta"):
                self.lbl_engine_meta.setText(f"{ctype} · {self.tuning.scan_fps} FPS · 0 MB VRAM")

        self.hw_badge.setText(self._format_hw_badge_text())
        self.hw_badge.setToolTip(format_hardware_summary(self.hw_profile, self.tuning))
        self.lbl_scene_tag.setText(ui(f"Live Capture · {self.tuning.scan_fps} FPS", f"Canlı Yakalama · {self.tuning.scan_fps} FPS"))
        self.card_ocr.set_metric(
            self.card_ocr.lbl_val.text(),
            sub_text=ui(f"Frame Lock · {self.tuning.ocr_intra_threads} Thread", f"Kare Kilidi · {self.tuning.ocr_intra_threads} Thread"),
        )
        ctype = self.translator.active_compute_type.upper()
        self.card_nmt.lbl_title.setText(ui(f"TRANSLATE ({ctype})", f"ÇEVİRİ ({ctype})"))
        self.card_nmt.set_metric(
            self.card_nmt.lbl_val.text(),
            badge_text=f"{self.translator.cpu_threads} THREAD",
        )
        self._update_session_kpi()
        self._save_settings()

    def _start_model_loading(self) -> None:
        self.loader_thread = ModelLoaderThread(self.translator, self.ocr_engine, parent=self)
        self.loader_thread.progress.connect(self._on_model_progress)
        self.loader_thread.finished_ok.connect(self._on_model_ready)
        self.loader_thread.failed.connect(self._on_model_failed)
        self.loader_thread.start()

    def _on_model_progress(self, msg: str, pct: int) -> None:
        self._set_engine_status(msg, "#F59E0B")
        self.progress_bar.setValue(pct)

    def _on_model_ready(self) -> None:
        ctype = self.translator.active_compute_type.upper()
        self.hw_badge.setText(self._format_hw_badge_text())
        self.hw_badge.setToolTip(format_hardware_summary(self.hw_profile, self.tuning))
        self.card_nmt.lbl_title.setText(ui(f"TRANSLATE ({ctype})", f"ÇEVİRİ ({ctype})"))
        self._set_engine_status(ui("Engine Ready", "Motor Hazır"), "#22C55E")
        self.progress_bar.setValue(100)
        self.progress_bar.hide()
        self.btn_toggle.setEnabled(True)
        self.btn_test.setEnabled(True)
        self.btn_benchmark.setEnabled(True)

    def _on_model_failed(self, err: str) -> None:
        self._set_engine_status(ui(f"Error: {err}", f"Hata: {err}"), "#EF4444")

    def open_roi_selector(self) -> None:
        if self.roi_selector.isVisible():
            return
        if QApplication.activeModalWidget() is not None:
            return

        # On Wayland, choose what to share first and draw the region afterwards.
        if self._select_region_after_share:
            self._release_screen_capture()  # a cancelled prompt may report nothing: ask again
        capture = self._ensure_screen_capture()
        if capture is not None and not capture.has_frame:
            self._select_region_after_share = True
            self._show_waiting_for_share()
            return
        if capture is not None and capture.is_window:
            self._pick_window_region()
            return

        is_ocr_active = bool(self.worker is not None and self.worker.running)
        is_audio_active = bool(self.audio_worker is not None and self.audio_worker.isRunning())
        was_running = is_ocr_active or is_audio_active
        self._resume_after_roi = was_running
        if was_running:
            self.toggle_translation()

        # Alan seçerken overlay ve ana pencere arkadaki oyunu/videoyu kapatmasın
        self._restore_overlay_after_roi = self.overlay.isVisible()
        if self._restore_overlay_after_roi:
            self.overlay.hide()

        self._restore_window_after_roi = self.isVisible() and not self.isMinimized()
        if self._restore_window_after_roi:
            self.hide()

        self.roi_selector.show_selector()

    def _on_roi_cancelled(self) -> None:
        if self._restore_overlay_after_roi:
            self._restore_overlay_after_roi = False
            self.overlay.show()
        if self._restore_window_after_roi:
            self._restore_window_after_roi = False
            self.showNormal()
            self.raise_()
            self.activateWindow()
        if self._resume_after_roi and self.translator.is_ready:
            self._resume_after_roi = False
            self.toggle_translation()

    def _on_roi_selected(self, new_roi: Dict[str, int]) -> None:
        self.roi = self._validate_roi(new_roi)
        if self._restore_overlay_after_roi:
            self._restore_overlay_after_roi = False
            self.overlay.show()
        self.overlay.align_to_roi(self.roi)
        self.lbl_roi_badge.setText(f"{self.roi['width']} × {self.roi['height']} px")
        self.btn_select_roi.setText(ui(f" Select Region {self.roi['width']}×{self.roi['height']}", f"  Alan Seç   {self.roi['width']}×{self.roi['height']}"))
        self._update_session_kpi()
        self._save_settings()

        if self._restore_window_after_roi:
            self._restore_window_after_roi = False
            self.showNormal()
            self.raise_()
            self.activateWindow()

        if self._resume_after_roi and self.translator.is_ready:
            self._resume_after_roi = False
            self.toggle_translation()
        else:
            key = self._hotkeys.get("toggle", "F8")
            self.overlay.set_subtitle(
                ui(
                    f"Subtitle region selected. Press {key} to start translating.",
                    f"Altyazı alanı seçildi. Çeviriyi başlatmak için {key} tuşuna basın.",
                )
            )

    def _on_appearance_changed(self) -> None:
        f_size = self.slider_font.value()
        alpha = self.slider_alpha.value()
        alpha_pct = int(alpha / 255 * 100)
        bilingual = self.chk_bilingual.isChecked()
        auto_fit = self.chk_autofit.isChecked()

        self.lbl_font_cap.setText(ui("Size", "Boyut") if auto_fit else ui("Fixed", "Sabit"))
        self.lbl_font_val.setText(f"{f_size} pt")
        self.lbl_alpha_val.setText(ui(f"{alpha_pct}%", f"%{alpha_pct}"))
        self._update_designer_button_styles()

        # Sinematik Önizleme Sahnesi & Sıkı Altyazı Pill'ini Güncelle
        preview_font_pt = max(11, min(16, int(f_size * 0.56)))
        en_font_pt = max(9, int(preview_font_pt * 0.76))
        if hasattr(self, "tight_preview_pill"):
            self.tight_preview_pill.setStyleSheet(
                f"""
                QFrame {{
                    background-color: rgba(20, 20, 24, {alpha});
                    border: 1px solid #2C2C34;
                    border-radius: 7px;
                }}
                """
            )
        self.lbl_en_preview.setStyleSheet(
            f"color: #71717A; font-size: {en_font_pt}pt; font-weight: 500; border: none; background: transparent;"
        )
        self.lbl_tr_preview.setStyleSheet(
            f"color: {self._selected_color}; font-size: {preview_font_pt}pt; font-weight: 700; border: none; background: transparent;"
        )

        # Görünüm Sekmesindeki Sıkı Hizalama Simülasyon Pill'lerini Canlı Güncelle
        sim_pill_css = (
            f"QLabel {{ color: {self._selected_color}; background-color: rgba(14, 14, 18, {alpha}); "
            f"border: 1px solid rgba(255, 255, 255, 30); border-radius: 6px; "
            f"padding: 6px 14px; font-size: {max(10, preview_font_pt - 1)}pt; font-weight: 700; }}"
        )
        if hasattr(self, "_sim_short_pill"):
            self._sim_short_pill.setStyleSheet(sim_pill_css)
        if hasattr(self, "_sim_long_pill"):
            self._sim_long_pill.setStyleSheet(sim_pill_css)

        self.overlay.update_appearance(
            font_size=f_size,
            text_color=self._selected_color,
            bg_alpha=alpha,
            overlay_mode=self._selected_overlay_mode,
            show_bilingual=bilingual,
            auto_fit_font=auto_fit,
        )
        self.overlay.align_to_roi(self.roi)
        self._save_settings()

    def _on_ocr_mode_changed(self) -> None:
        mode = self.combo_ocr_mode.currentData()
        self.ocr_engine.set_mode(mode)
        self._sync_ocr_badge(mode)
        self._save_settings()

    def _sync_backend_inputs_visibility(self) -> None:
        backend = self.combo_tr_backend.currentData() if hasattr(self, "combo_tr_backend") else BACKEND_LOCAL_CT2
        is_local = backend == BACKEND_LOCAL_CT2
        needs_key = backend in (BACKEND_GEMINI, BACKEND_DEEPL, BACKEND_OPENAI_COMPAT)
        self.edit_tr_endpoint.setVisible(not is_local)
        self.edit_tr_model.setVisible(not is_local and backend != BACKEND_DEEPL)
        self.edit_tr_apikey.setVisible(needs_key)
        self.btn_test_backend.setVisible(not is_local)
        if not is_local:
            if not self.edit_tr_endpoint.text().strip():
                self.edit_tr_endpoint.setPlaceholderText(DEFAULT_ENDPOINTS.get(backend, ""))
            if not self.edit_tr_model.text().strip():
                self.edit_tr_model.setPlaceholderText(DEFAULT_MODELS.get(backend, ""))

    def _on_translation_backend_changed(self) -> None:
        new_backend = str(self.combo_tr_backend.currentData() or BACKEND_LOCAL_CT2)
        prev_backend = getattr(self, "_prev_tr_backend", new_backend)
        if new_backend != prev_backend:
            known_default_eps = set(DEFAULT_ENDPOINTS.values())
            known_default_models = set(DEFAULT_MODELS.values())
            cur_ep = self.edit_tr_endpoint.text().strip()
            cur_mdl = self.edit_tr_model.text().strip()
            if cur_ep in known_default_eps:
                self.edit_tr_endpoint.blockSignals(True)
                self.edit_tr_endpoint.setText(DEFAULT_ENDPOINTS.get(new_backend, ""))
                self.edit_tr_endpoint.blockSignals(False)
            if cur_mdl in known_default_models:
                self.edit_tr_model.blockSignals(True)
                self.edit_tr_model.setText(DEFAULT_MODELS.get(new_backend, ""))
                self.edit_tr_model.blockSignals(False)
            self._prev_tr_backend = new_backend

        self._sync_backend_inputs_visibility()
        cfg = ContextBackendConfig(
            backend=new_backend,
            endpoint=self.edit_tr_endpoint.text().strip(),
            model=self.edit_tr_model.text().strip(),
            api_key=self.edit_tr_apikey.text().strip(),
            context_window=int(self.settings.get("context_window", 3)),
            timeout_sec=float(self.settings.get("context_timeout_sec", 3.0)),
        )
        self.translator.update_config(cfg)
        self._save_settings()

    def _on_test_translation_backend(self) -> None:
        self._on_translation_backend_changed()
        ok, detail = self.translator.test_connection()
        if ok:
            QMessageBox.information(
                self,
                self.i18n.t("backend_test_ok"),
                f"{self.i18n.t('backend_test_ok')}:\n{detail}",
            )
        else:
            QMessageBox.warning(
                self,
                self.i18n.t("backend_test_fail"),
                f"{self.i18n.t('backend_test_fail')}:\n{detail}",
            )

    def _on_ui_language_changed(self) -> None:
        lang = str(self.combo_ui_lang.currentData() or "tr")
        self.i18n.set_language(lang)
        set_ui_language(lang)
        self._save_settings()
        if hasattr(self, "btn_tab_main"):
            self.btn_tab_main.set_nav_text(self.i18n.t("tab_studio"))
            self.btn_tab_appearance.set_nav_text(self.i18n.t("tab_appearance"))
            self.btn_tab_history.set_nav_text(self.i18n.t("tab_history"))
            self.btn_tab_settings.set_nav_text(self.i18n.t("tab_settings"))
        if hasattr(self, "combo_target_app"):
            self.btn_refresh_windows.setToolTip(self.i18n.t("target_app_refresh"))
            self.combo_target_app.setToolTip(self.i18n.t("target_app_tooltip"))
            self._refresh_target_windows()
            QMessageBox.information(
                self,
                "SubVision AI",
                ui(
                    "Restart SubVision to change all of the text to English.",
                    "Tüm metinlerin Türkçeye geçmesi için SubVision'ı yeniden başlatın.",
                ),
            )

    def _refresh_target_windows(self) -> None:
        if not hasattr(self, "combo_target_app"):
            return

        current_spec = self._target_window
        self.combo_target_app.blockSignals(True)
        self.combo_target_app.clear()

        if sys.platform != "win32":
            self.combo_target_app.addItem(self.i18n.t("target_app_unsupported_os"), None)
            self.combo_target_app.setEnabled(False)
            if hasattr(self, "btn_refresh_windows"):
                self.btn_refresh_windows.setEnabled(False)
            self.combo_target_app.blockSignals(False)
            self._update_target_hint_label()
            return

        self.combo_target_app.addItem(self.i18n.t("target_app_all"), None)
        windows = list_visible_windows(exclude_own_pid=True)

        selected_idx = 0
        for win in windows:
            spec = TargetWindowSpec(
                hwnd=win.hwnd,
                process_name=win.process_name,
                title=win.title,
            )
            self.combo_target_app.addItem(win.display_label(), spec)
            item_idx = self.combo_target_app.count() - 1
            if current_spec and current_spec.is_active and selected_idx == 0:
                if current_spec.hwnd and win.hwnd == current_spec.hwnd:
                    selected_idx = item_idx
                elif current_spec.process_name and win.process_name == current_spec.process_name:
                    selected_idx = item_idx
                elif not current_spec.process_name and current_spec.title and win.title.lower() == current_spec.title.lower():
                    selected_idx = item_idx

        # Kayıtlı hedef uygulama henüz açılmadıysa seçili olarak koru
        if current_spec and current_spec.is_active and selected_idx == 0:
            missing_spec = TargetWindowSpec(
                hwnd=0,
                process_name=current_spec.process_name,
                title=current_spec.title,
            )
            missing_lbl = self.i18n.t(
                "target_app_saved_missing", target=missing_spec.short_label()
            )
            self.combo_target_app.addItem(missing_lbl, missing_spec)
            selected_idx = self.combo_target_app.count() - 1

        self.combo_target_app.setCurrentIndex(selected_idx)
        chosen = self.combo_target_app.currentData()
        self._target_window = chosen if isinstance(chosen, TargetWindowSpec) and chosen.is_active else None
        self.combo_target_app.blockSignals(False)

        if self.worker and self.worker.running:
            self.worker.set_target_filter(self._target_window)
        self._update_target_hint_label()

    def _update_target_hint_label(self, is_waiting: bool = False) -> None:
        if not self._target_window or not self._target_window.is_active:
            if hasattr(self, "_target_dot"):
                self._target_dot.setStyleSheet("background-color: #52525B; border-radius: 3px; border: none;")
            if hasattr(self, "lbl_target_hint"):
                self.lbl_target_hint.setText("")
            return
        label = self._target_window.short_label()
        if is_waiting:
            if hasattr(self, "_target_dot"):
                self._target_dot.setStyleSheet("background-color: #F59E0B; border-radius: 3px; border: none;")
            if hasattr(self, "lbl_target_hint"):
                self.lbl_target_hint.setText(ui("Paused for Alt+Tab", "Alt+Tab Beklemede"))
        else:
            if hasattr(self, "_target_dot"):
                self._target_dot.setStyleSheet("background-color: #22C55E; border-radius: 3px; border: none;")
            if hasattr(self, "lbl_target_hint"):
                self.lbl_target_hint.setText(ui(f"Locked: {label}", f"Kilitli: {label}"))

    def _on_target_app_changed(self) -> None:
        if not hasattr(self, "combo_target_app"):
            return
        data = self.combo_target_app.currentData()
        self._target_window = data if isinstance(data, TargetWindowSpec) and data.is_active else None
        self._update_target_hint_label(is_waiting=False)
        if self.worker and self.worker.running:
            self.worker.set_target_filter(self._target_window)
            if self._target_window is None and not self.overlay.isVisible():
                self.overlay.show()
        self._save_settings()

    def _on_target_focus_changed(self, is_focused: bool) -> None:
        is_ocr_active = bool(self.worker and self.worker.running)
        if not is_ocr_active:
            return
        target_lbl = self._target_window.short_label() if self._target_window else ui("Target", "Hedef")
        if not is_focused:
            self.overlay.set_subtitle("")
            self.overlay.hide()
            self._update_target_hint_label(is_waiting=True)
            self._set_engine_status(
                ui(f"Waiting ({target_lbl})", f"Beklemede ({target_lbl})"),
                "#F59E0B",
                studio_badge=ui("WAIT", "BEKLE"),
                studio_badge_kind="waiting",
            )
            self.lbl_toggle_desc.setText(
                self.i18n.t("target_app_waiting", target=target_lbl)
            )
        else:
            if not self.roi_selector.isVisible():
                self.overlay.show()
            self._update_target_hint_label(is_waiting=False)
            self._set_engine_status(
                ui(f"Live ({self.tuning.scan_fps} FPS)", f"Canlı Aktif ({self.tuning.scan_fps} FPS)"),
                "#22C55E",
                studio_badge=ui("LIVE", "CANLI"),
                studio_badge_kind="live",
            )
            if self._target_window and self._target_window.is_active:
                self.lbl_toggle_desc.setText(
                    self.i18n.t("target_app_active", target=target_lbl)
                )
            else:
                self.lbl_toggle_desc.setText(ui("Tight Fit · Live Capture Active", "Sıkı Hizalama · Canlı Yakalama Aktif"))

    def check_for_updates_async(self, silent: bool = False) -> None:
        if UpdateCheckerThread is None:
            return
        if self.update_thread and self.update_thread.isRunning():
            return
        if not silent and hasattr(self, "lbl_update_status"):
            self.lbl_update_status.setText(self.i18n.t("updates_checking"))
        self.update_thread = UpdateCheckerThread(current_version=APP_VERSION, parent=self)
        self.update_thread.update_checked.connect(
            lambda info: self._on_update_checked(info, silent=silent)
        )
        self.update_thread.start()

    def _on_update_checked(self, info: UpdateInfo, silent: bool = False) -> None:
        if info.error:
            if not silent and hasattr(self, "lbl_update_status"):
                self.lbl_update_status.setText(self.i18n.t("updates_error"))
            return
        if info.is_update_available:
            self._latest_update_info = info
            self._latest_release_url = info.release_url
            msg = self.i18n.t(
                "updates_available",
                latest=info.latest_version,
                current=info.current_version,
            )
            if hasattr(self, "lbl_update_status"):
                self.lbl_update_status.setText(msg)
                self.lbl_update_status.setStyleSheet("color: #FACC15; font-size: 8.2pt; font-weight: 700;")
            if hasattr(self, "btn_open_release"):
                if info.has_direct_installer:
                    self.btn_open_release.setText(ui(f"Update Now (v{info.latest_version})", f"Şimdi Güncelle (v{info.latest_version})"))
                else:
                    self.btn_open_release.setText(self.i18n.t("updates_download"))
                self.btn_open_release.setVisible(True)

            # Aynı oturumda kullanıcıya yalnızca bir kez otomatik güncelleme önerisi göster
            already_prompted = getattr(self, "_update_prompted_version", None) == info.latest_version
            if (not already_prompted) or (not silent):
                self._update_prompted_version = info.latest_version
                self._prompt_install_update(info)
        elif not silent and hasattr(self, "lbl_update_status"):
            self.lbl_update_status.setText(
                self.i18n.t("updates_up_to_date", version=info.current_version)
            )
            self.lbl_update_status.setStyleSheet("color: #34D399; font-size: 8.2pt;")

    def _prompt_install_update(self, info: UpdateInfo) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(ui("SubVision AI — New Version Available", "SubVision AI — Yeni Sürüm Mevcut"))
        box.setIcon(QMessageBox.Icon.Information)
        size_mb = f" ({info.asset_size / (1024 * 1024):.1f} MB)" if info.asset_size > 0 else ""
        notes_preview = (info.release_notes or "").strip()
        if len(notes_preview) > 360:
            notes_preview = notes_preview[:360].rstrip() + "..."
        body = (
            ui(f"SubVision AI v{info.latest_version} is ready (current: v{info.current_version}).\n\nThe app can download the new package from GitHub Releases and update itself{size_mb}.", f"Yeni SubVision AI v{info.latest_version} sürümü hazır (mevcut: v{info.current_version}).\n\n"
            f"Uygulama GitHub Releases üzerinden yeni paketi indirip otomatik olarak güncelleyebilir{size_mb}.")
        )
        if notes_preview:
            body += ui(f"\n\nRelease Notes:\n{notes_preview}", f"\n\nSürüm Notları:\n{notes_preview}")
        box.setText(body)

        btn_install = None
        if info.has_direct_installer and UpdateDownloadThread is not None:
            btn_install = box.addButton(ui("Update Now", "Şimdi Güncelle"), QMessageBox.ButtonRole.AcceptRole)
        btn_web = box.addButton(ui("Open on GitHub", "GitHub'da Aç"), QMessageBox.ButtonRole.ActionRole)
        box.addButton(ui("Later", "Daha Sonra"), QMessageBox.ButtonRole.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if btn_install is not None and clicked == btn_install:
            self._start_auto_update()
        elif clicked == btn_web:
            self._open_latest_release_page()

    def _start_auto_update(self) -> None:
        info: Optional[UpdateInfo] = getattr(self, "_latest_update_info", None)
        if not info or not info.has_direct_installer or UpdateDownloadThread is None:
            self._open_latest_release_page()
            return

        dl_thread: Optional[UpdateDownloadThread] = getattr(self, "_update_download_thread", None)
        if dl_thread and dl_thread.isRunning():
            return

        updates_dir = os.path.join(DATA_DIR, "updates")
        progress = QProgressDialog(
            ui(f"Downloading SubVision AI v{info.latest_version}...", f"SubVision AI v{info.latest_version} indiriliyor..."),
            ui("Cancel", "İptal"),
            0,
            100,
            self,
        )
        progress.setWindowTitle(ui("SubVision AI — Automatic Update", "SubVision AI — Otomatik Güncelleme"))
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setMinimumWidth(420)
        progress.setValue(0)
        self._update_progress_dlg = progress

        thread = UpdateDownloadThread(info=info, dest_dir=updates_dir, parent=self)
        self._update_download_thread = thread

        def _on_progress(downloaded: int, total: int) -> None:
            if not progress.isVisible():
                return
            if total > 0:
                pct = max(0, min(100, int(downloaded * 100 / total)))
                progress.setMaximum(100)
                progress.setValue(pct)
                progress.setLabelText(
                    ui(f"Downloading SubVision AI v{info.latest_version}...\n{downloaded / (1024 * 1024):.1f} MB / {total / (1024 * 1024):.1f} MB ({pct}%)", f"SubVision AI v{info.latest_version} indiriliyor...\n"
                    f"{downloaded / (1024 * 1024):.1f} MB / {total / (1024 * 1024):.1f} MB (%{pct})")
                )
            else:
                progress.setMaximum(0)
                progress.setLabelText(
                    ui(f"Downloading SubVision AI v{info.latest_version}... ({downloaded / (1024 * 1024):.1f} MB)", f"SubVision AI v{info.latest_version} indiriliyor... "
                    f"({downloaded / (1024 * 1024):.1f} MB)")
                )

        def _on_status(msg: str) -> None:
            if progress.isVisible():
                progress.setLabelText(msg)

        def _on_finished(installer_path: str, error_msg: str) -> None:
            progress.close()
            self._update_progress_dlg = None
            if error_msg:
                if any(word in error_msg.lower() for word in ("cancelled", "iptal")):
                    return
                res = QMessageBox.warning(
                    self,
                    ui("Update Error", "Güncelleme Hatası"),
                    ui(f"Couldn't download the update:\n{error_msg}\n\nOpen the GitHub releases page in your browser?", f"Otomatik güncelleme indirilemedi:\n{error_msg}\n\n"
                    "GitHub sürüm sayfasını tarayıcıda açmak ister misiniz?"),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if res == QMessageBox.StandardButton.Yes:
                    self._open_latest_release_page()
                return

            try:
                should_exit, status_msg = apply_downloaded_update(installer_path)
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    ui("Couldn't Start Update", "Güncelleme Başlatılamadı"),
                    ui(f"An error occurred while starting the installer:\n{exc}", f"Kurulum başlatılırken hata oluştu:\n{exc}"),
                )
                return

            if should_exit:
                self.stop_translation(reset_ui=False)
                self._force_quit = True
                QTimer.singleShot(150, QApplication.quit)
            else:
                QMessageBox.information(self, ui("SubVision AI Update", "SubVision AI Güncelleme"), status_msg)

        progress.canceled.connect(thread.cancel)
        thread.progress_changed.connect(_on_progress)
        thread.status_changed.connect(_on_status)
        thread.download_finished.connect(_on_finished)
        thread.start()

    def _open_latest_release_page(self) -> None:
        if self._latest_release_url and is_trusted_update_url(self._latest_release_url):
            webbrowser.open(self._latest_release_url)

    def _refresh_profile_combo(self) -> None:
        if not hasattr(self, "combo_profile"):
            return
        cur = self.combo_profile.currentData()
        self.combo_profile.blockSignals(True)
        self.combo_profile.clear()
        for name in self.profile_manager.list_names():
            cfg = self.profile_manager.get_profile(name) or {}
            proc = cfg.get("process_name")
            shown = ui("Default", "Varsayılan") if name == ProfileManager.DEFAULT_PROFILE_NAME else name
            label = f"{shown} ({proc})" if proc else shown
            self.combo_profile.addItem(label, name)
        idx = self.combo_profile.findData(cur)
        if idx >= 0:
            self.combo_profile.setCurrentIndex(idx)
        self.combo_profile.blockSignals(False)

    def _refresh_glossary_combo(self) -> None:
        if not hasattr(self, "combo_glossary_pack"):
            return
        self.combo_glossary_pack.blockSignals(True)
        self.combo_glossary_pack.clear()
        self.combo_glossary_pack.addItem(ui("Off (Built-in Glossary Only)", "Kapalı (Yalnızca Dahili Sözlük)"), "none")
        if self.custom_glossary.packs:
            self.combo_glossary_pack.addItem(
                ui(f"All Custom Packs ({len(self.custom_glossary.packs)} packs)", f"Tüm Özel Paketler ({len(self.custom_glossary.packs)} paket)"), "all"
            )
            for pid, pack in self.custom_glossary.packs.items():
                self.combo_glossary_pack.addItem(pack.name, pid)
        idx = self.combo_glossary_pack.findData(self.custom_glossary.active_pack_id)
        if idx >= 0:
            self.combo_glossary_pack.setCurrentIndex(idx)
        self.combo_glossary_pack.blockSignals(False)

    def _on_glossary_pack_changed(self) -> None:
        pid = str(self.combo_glossary_pack.currentData() or "none")
        self.custom_glossary.set_active_pack(pid)
        self.translator.clear_cache()
        self._save_settings()

    def _refresh_lang_pair_combo(self) -> None:
        if not hasattr(self, "lang_pair_combo"):
            return
        self.lang_pair_combo.blockSignals(True)
        self.lang_pair_combo.clear()
        saved_pair = str(self.settings.get("lang_pair", DEFAULT_LANG_PAIR)).strip().lower()
        for pack in self.lang_pack_manager.list_packs():
            if self.lang_pack_manager.is_installed(pack.pair_id):
                badge = f"✓ {self.i18n.t('lang_pair_installed')}"
            else:
                badge = f"~{pack.approx_size_mb} MB · {self.i18n.t('lang_pair_downloadable')}"
            self.lang_pair_combo.addItem(f"{pack.display_name}  [{badge}]", pack.pair_id)
        idx = self.lang_pair_combo.findData(saved_pair)
        if idx >= 0:
            self.lang_pair_combo.setCurrentIndex(idx)
        self.lang_pair_combo.blockSignals(False)

    def _on_lang_pair_changed(self) -> None:
        if not hasattr(self, "lang_pair_combo"):
            return
        pair_id = str(self.lang_pair_combo.currentData() or DEFAULT_LANG_PAIR).strip().lower()
        self.settings["lang_pair"] = pair_id
        pack = self.lang_pack_manager.get_pack(pair_id)
        if hasattr(self, "card_nmt") and pack is not None:
            self.card_nmt.set_metric(
                self.card_nmt.lbl_val.text(),
                sub_text=f"Opus-MT {pack.source_lang.upper()} → {pack.target_lang.upper()}",
            )
        if hasattr(self, "lbl_lang_pair_hint"):
            changed = pair_id != getattr(self._local_translator, "lang_pair", DEFAULT_LANG_PAIR)
            self.lbl_lang_pair_hint.setText(
                self.i18n.t("lang_pair_restart_hint", pair=pair_id.upper())
            )
            self.lbl_lang_pair_hint.setVisible(changed)
        self._save_settings()

    def _on_mps_accel_toggled(self, checked: bool) -> None:
        is_checked = bool(checked)
        if hasattr(self, "chk_mps_accel") and self.chk_mps_accel.isChecked() != is_checked:
            self.chk_mps_accel.blockSignals(True)
            self.chk_mps_accel.setChecked(is_checked)
            self.chk_mps_accel.blockSignals(False)
        self.settings["nmt_device"] = "mps" if is_checked else "cpu"
        self._save_settings()

    def _open_glossary_hub_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(self.i18n.t("glossary_hub_title"))
        dlg.setMinimumSize(480, 360)
        dlg.setStyleSheet(
            """
            QDialog { background-color: #0E0E11; color: #F4F4F5; }
            QLabel { color: #D4D4D8; font-size: 8.8pt; }
            QListWidget {
                background-color: #141417; color: #F4F4F5;
                border: 1px solid #24242A; border-radius: 8px; padding: 4px;
            }
            QListWidget::item { padding: 7px 10px; border-radius: 5px; }
            QListWidget::item:selected { background-color: #25252D; color: #FFFFFF; }
            QPushButton {
                background-color: #1E1E24; color: #F4F4F5;
                border: 1px solid #32323C; border-radius: 7px;
                padding: 6px 14px; font-weight: 600;
            }
            QPushButton:hover { background-color: #2B2B34; border-color: #52525E; }
            QPushButton:disabled { color: #52525B; background-color: #151519; }
            """
        )

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        lbl_status = QLabel(self.i18n.t("glossary_hub_loading"))
        lbl_status.setWordWrap(True)
        lay.addWidget(lbl_status)

        list_widget = QListWidget()
        lay.addWidget(list_widget, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_install = QPushButton(self.i18n.t("glossary_hub_install_btn"))
        btn_install.setEnabled(False)
        btn_close = QPushButton("Kapat" if self.i18n.lang == "tr" else "Close")
        btn_close.clicked.connect(dlg.reject)
        btn_row.addWidget(btn_install)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        def _populate(items: List[RemoteGlossaryItem]) -> None:
            list_widget.clear()
            if not items:
                lbl_status.setText(self.i18n.t("glossary_hub_empty"))
                return
            lbl_status.setText(f"{len(items)} paket bulundu" if self.i18n.lang == "tr" else f"{len(items)} pack(s) found")
            for item in items:
                status_tag = (
                    self.i18n.t("glossary_hub_installed")
                    if item.is_local
                    else self.i18n.t("glossary_hub_available")
                )
                size_kb = max(1, round(item.size_bytes / 1024)) if item.size_bytes else 0
                label = f"{item.pack_id}  ({size_kb} KB · {status_tag})"
                row = QListWidgetItem(label)
                row.setData(Qt.ItemDataRole.UserRole, item)
                list_widget.addItem(row)

        def _on_sel_changed() -> None:
            cur = list_widget.currentItem()
            item = cur.data(Qt.ItemDataRole.UserRole) if cur else None
            btn_install.setEnabled(isinstance(item, RemoteGlossaryItem) and bool(item.download_url))

        list_widget.currentItemChanged.connect(lambda _c, _p: _on_sel_changed())

        def _on_install_clicked() -> None:
            cur = list_widget.currentItem()
            item = cur.data(Qt.ItemDataRole.UserRole) if cur else None
            if not isinstance(item, RemoteGlossaryItem) or not item.download_url:
                return
            btn_install.setEnabled(False)
            lbl_status.setText(f"{item.pack_id}...")
            inst_thread = _GlossaryHubInstallThread(self.glossary_hub, item, parent=dlg)

            def _on_installed(pack_id: str, _path: str) -> None:
                self.custom_glossary.reload()
                self._refresh_glossary_combo()
                lbl_status.setText(self.i18n.t("glossary_hub_install_ok", pack=pack_id))
                btn_install.setEnabled(True)

            def _on_inst_err(err: str) -> None:
                lbl_status.setText(self.i18n.t("glossary_hub_install_err", err=err))
                btn_install.setEnabled(True)

            inst_thread.installed.connect(_on_installed)
            inst_thread.failed.connect(_on_inst_err)
            self._glossary_hub_thread = inst_thread
            inst_thread.start()

        btn_install.clicked.connect(_on_install_clicked)

        fetch_thread = _GlossaryHubFetchThread(self.glossary_hub, parent=dlg)
        fetch_thread.fetched.connect(_populate)
        fetch_thread.failed.connect(
            lambda err: lbl_status.setText(self.i18n.t("glossary_hub_install_err", err=err))
        )
        self._glossary_hub_thread = fetch_thread
        fetch_thread.start()
        dlg.exec()
        if fetch_thread.isRunning():
            fetch_thread.wait(1500)
        if self._glossary_hub_thread and self._glossary_hub_thread.isRunning():
            self._glossary_hub_thread.wait(1500)

    def _on_save_profile_clicked(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            ui("Save Profile", "Profil Kaydet"),
            ui("Profile name (e.g. Spider-Man 2, Netflix, VLC):", "Profil adı (örn. Spider-Man 2, Netflix, VLC):"),
            text=str(self.combo_profile.currentData() or ui("Game Profile", "Oyun Profili")),
        )
        if not ok or not name.strip():
            return
        default_proc = self._target_window.process_name if self._target_window else ""
        if not default_proc and sys.platform.startswith("linux"):
            saved = self.profile_manager.get_profile(name.strip()) or {}
            default_proc = saved.get("process_name") or guess_game(running_programs())
        proc, _ = QInputDialog.getText(
            self,
            ui("Automatic App Matching (Optional)", "Otomatik Uygulama Eşleştirme (Opsiyonel)"),
            ui("Optional .exe name (e.g. vlc.exe, Spider-Man2.exe — can be left blank):", "İsteğe bağlı .exe adı (örn. vlc.exe, Spider-Man2.exe — boş bırakılabilir):"),
            text=default_proc,
        )
        self.profile_manager.save_profile(
            name=name.strip(),
            roi=self.roi,
            ocr_mode=str(self.combo_ocr_mode.currentData() or "fast_mask"),
            overlay_mode=self._selected_overlay_mode,
            text_color=self._selected_color,
            glossary_pack=str(self.combo_glossary_pack.currentData() or "none"),
            process_name=proc.strip(),
            narration=self._narration_settings(),
        )
        self._refresh_profile_combo()
        idx = self.combo_profile.findData(name.strip())
        if idx >= 0:
            self.combo_profile.setCurrentIndex(idx)
        self._save_settings()

    def _on_delete_profile_clicked(self) -> None:
        name = str(self.combo_profile.currentData() or "")
        if self.profile_manager.delete_profile(name):
            self._refresh_profile_combo()
            self._save_settings()

    def _narration_settings(self) -> dict:
        settings = {"dialogue_panel": self.chk_dialogue_panel.isChecked(), "chat_log_read": self._chat_read()}
        if self.narrator is not None:  # don't overwrite a choice this computer can't show
            settings["chat_log_voices"] = self._chat_voices()
            settings["separate_voices"] = self.chk_separate_voices.isChecked()
            settings["voice_pack"] = self.combo_voice_pack.currentData()
            settings["skill_voices_on"] = self.chk_skill_voices.isChecked()
            settings["skill_voices"] = self._skill_voices()
            settings["narrate"] = self.chk_narrate.isChecked()
            settings["voice"] = self.combo_voice.currentData()
        return settings

    def _apply_narration_settings(self, cfg: dict) -> None:
        """Profiles saved without these leave narration as it is."""
        if "dialogue_panel" in cfg:
            self.chk_dialogue_panel.setChecked(bool(cfg["dialogue_panel"]))
        if isinstance(cfg.get("chat_log_read"), list):
            for key, switch in self._chat_read_switches.items():
                switch.setChecked(key in cfg["chat_log_read"])
        if self.narrator is None:
            return
        if "voice_pack" in cfg:
            self.combo_voice_pack.setCurrentIndex(max(0, self.combo_voice_pack.findData(cfg["voice_pack"])))
        if "skill_voices_on" in cfg:
            self.chk_skill_voices.setChecked(bool(cfg["skill_voices_on"]))
        if isinstance(cfg.get("skill_voices"), dict):
            for skill, combo in self._skill_voice_combos.items():
                combo.setCurrentIndex(max(0, combo.findData(cfg["skill_voices"].get(skill))))
        if "separate_voices" in cfg:
            self.chk_separate_voices.setChecked(bool(cfg["separate_voices"]))
        if isinstance(cfg.get("chat_log_voices"), dict):
            for key, combo in self._chat_voice_combos.items():
                combo.setCurrentIndex(max(0, combo.findData(cfg["chat_log_voices"].get(key))))
        if cfg.get("voice"):
            index = self.combo_voice.findData(cfg["voice"])
            if index >= 0:
                self.combo_voice.setCurrentIndex(index)
        if "narrate" in cfg:
            self.chk_narrate.setChecked(bool(cfg["narrate"]))

    def _apply_profile_by_name(self, name: str) -> None:
        cfg = self.profile_manager.get_profile(name)
        if not cfg:
            return
        self._apply_narration_settings(cfg)
        if isinstance(cfg.get("roi"), dict):
            self.roi = self._validate_roi(cfg["roi"])
            self.overlay.align_to_roi(self.roi)
            if self.worker and self.worker.running:
                if not (self.screen_capture is not None and self.screen_capture.is_window):
                    self.worker.update_roi(self.roi)
        if cfg.get("ocr_mode"):
            idx = self.combo_ocr_mode.findData(cfg["ocr_mode"])
            if idx >= 0:
                self.combo_ocr_mode.setCurrentIndex(idx)
        if cfg.get("overlay_mode"):
            self._selected_overlay_mode = cfg["overlay_mode"]
        if cfg.get("text_color"):
            self._selected_color = cfg["text_color"]
        if cfg.get("glossary_pack"):
            gidx = self.combo_glossary_pack.findData(cfg["glossary_pack"])
            if gidx >= 0:
                self.combo_glossary_pack.setCurrentIndex(gidx)
        self._update_designer_button_styles()
        self._on_appearance_changed()

    def _on_profile_selected(self) -> None:
        name = str(self.combo_profile.currentData() or "")
        if name:
            self._apply_profile_by_name(name)
            self.lbl_toggle_desc.setText(self._profile_message(name))

    @staticmethod
    def _profile_message(name: str) -> str:
        shown = ui("Default", "Varsayılan") if name == ProfileManager.DEFAULT_PROFILE_NAME else name
        return ui(f"Profile: {shown}", f"Profil: {shown}")

    def _on_auto_profile_toggled(self, checked: bool) -> None:
        if checked:
            self._last_auto_proc = ""  # apply a game that is already running
            self._auto_profile_timer.start()
        else:
            self._auto_profile_timer.stop()
        self._save_settings()

    def _check_foreground_profile(self) -> None:
        if sys.platform.startswith("linux"):
            proc = match_running(self.profile_manager, running_programs())
            if not proc:
                self._last_auto_proc = ""  # so the next start of the game switches again
        else:
            proc = get_foreground_process_name()
        if not proc or proc == self._last_auto_proc:
            return
        self._last_auto_proc = proc
        matched = self.profile_manager.match_process(proc)
        if matched and matched != str(self.combo_profile.currentData() or ""):
            idx = self.combo_profile.findData(matched)
            if idx >= 0:
                self.combo_profile.setCurrentIndex(idx)
                if self.tray_icon is not None:  # the game has focus, so tell the desktop
                    self.tray_icon.showMessage("SubVision AI", self._profile_message(matched))

    def _on_hotkeys_changed(self) -> None:
        for hk_key, cb in self._hk_combos.items():
            val = str(cb.currentData() or self._hotkeys[hk_key])
            self._hotkeys[hk_key] = val
            if hasattr(self, "_hk_cap_labels") and hk_key in self._hk_cap_labels:
                self._hk_cap_labels[hk_key].setText(val)
        is_active = bool((self.worker and self.worker.running) or (self.audio_worker and self.audio_worker.isRunning()))
        self._set_toggle_button_style(active=is_active)
        self._update_shortcut_labels()
        self._register_global_hotkeys()
        self._save_settings()

    def _waiting_text(self) -> str:
        key = self._hotkeys.get("sample", "F9")
        return ui(
            f"Waiting for subtitles — press Sample ({key}) to test.",
            f"Altyazı bekleniyor — test etmek için Örnek ({key}) butonunu kullanabilirsiniz.",
        )

    def _update_shortcut_labels(self) -> None:
        """Text that names a shortcut key, apart from the Start button."""
        roi_key = self._hotkeys.get("roi", "F7")
        sample_key = self._hotkeys.get("sample", "F9")
        self.btn_select_roi.setToolTip(
            ui(f"Select the subtitle region ({roi_key})", f"Altyazı bölgesini seçin ({roi_key})")
        )
        self.btn_test.setText(ui(f" Sample ({sample_key})", f" Örnek ({sample_key})"))
        # Replace the waiting message only; a subtitle may be showing there instead.
        if self.lbl_en_preview.text() == self._shown_waiting_text:
            self.lbl_en_preview.setText(self._waiting_text())
        self._shown_waiting_text = self._waiting_text()

    def _setup_system_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray_icon = QSystemTrayIcon(create_app_icon(), self)
        self.tray_icon.setToolTip(f"SubVision AI v{APP_VERSION}")
        menu = QMenu(self)

        act_show = QAction(ui("Show Studio", "Stüdyoyu Göster"), self)
        act_show.triggered.connect(self._restore_from_tray)
        menu.addAction(act_show)

        act_toggle = QAction(ui("Start / Stop Translation", "Çeviriyi Başlat / Durdur"), self)
        act_toggle.triggered.connect(self.toggle_translation)
        menu.addAction(act_toggle)

        act_roi = QAction(ui("Select Subtitle Region", "Altyazı Alanını Seç"), self)
        act_roi.triggered.connect(self.open_roi_selector)
        menu.addAction(act_roi)

        menu.addSeparator()

        act_quit = QAction(ui("Quit", "Çıkış"), self)
        act_quit.triggered.connect(self._quit_from_tray)
        menu.addAction(act_quit)

        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(
            lambda reason: self._restore_from_tray()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        self.tray_icon.show()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _quit_from_tray(self) -> None:
        self._force_quit = True
        self.close()

    def _copy_current_translation(self) -> None:
        tr = self.lbl_tr_preview.text().strip()
        if (
            tr
            and not tr.startswith(
                (
                    "Translation appears here",
                    "Translation will appear here",
                    "Türkçe çeviri burada",
                    "Türkçe çeviri orijinal altyazı boyutunda",
                )
            )
        ):
            QGuiApplication.clipboard().setText(tr)

    def _on_history_item_clicked(self, item: QListWidgetItem) -> None:
        tr_text = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(tr_text, str) and tr_text.strip():
            QGuiApplication.clipboard().setText(tr_text.strip())

    def _update_session_kpi(self) -> None:
        req = self.translator.total_requests
        hits = self.translator.cache_hits
        hit_pct = int((hits / req) * 100) if req > 0 else 0
        self.lbl_roi_badge.setText(f"{self.roi['width']} × {self.roi['height']} px")
        if hasattr(self, "btn_select_roi"):
            self.btn_select_roi.setText(ui(f" Select Region {self.roi['width']}×{self.roi['height']}", f"  Alan Seç   {self.roi['width']}×{self.roi['height']}"))
        self.card_stats.set_metric(
            ui(f"{req} Translations", f"{req} Çeviri"),
            sub_text=ui(f"ROI {self.roi['width']}×{self.roi['height']} · {hit_pct}%", f"ROI {self.roi['width']}×{self.roi['height']} · %{hit_pct}"),
            badge_text=ui(f"{hit_pct}% CACHE", f"%{hit_pct} CACHE") if req > 0 else f"{self.tuning.scan_fps} FPS",
            bar_pct=max(12, hit_pct),
        )

    def _retire_worker(self, thread_obj: Optional[QThread]) -> None:
        """Hâlâ sonlanmakta olan QThread'in GC ile yok edilip çökmesini önler."""
        if thread_obj is None:
            return
        if thread_obj.isRunning():
            self._retired_workers.append(thread_obj)
            thread_obj.finished.connect(
                lambda t=thread_obj: self._retired_workers.remove(t)
                if t in self._retired_workers
                else None
            )

    def _reset_ui_to_stopped_state(self, desc_text: Optional[str] = None) -> None:
        self._set_toggle_button_style(active=False)
        self._update_target_hint_label(is_waiting=False)
        self._set_engine_status(ui("Engine Ready", "Motor Hazır"), "#22C55E", studio_badge="", studio_badge_kind="muted")
        self.lbl_toggle_desc.setText(desc_text or ui("Tight Fit · Alt+Tab Protection", "Sıkı Hizalama · Alt+Tab Korumalı"))
        self.lbl_scene_tag.setText(ui(f"Ready · {self.tuning.scan_fps} FPS", f"Hazır · {self.tuning.scan_fps} FPS"))
        self.overlay.set_subtitle("")
        if not self.roi_selector.isVisible():
            self.overlay.show()

    def _ensure_screen_capture(self) -> Optional[ScreenShareCapture]:
        """On Wayland, starts screen sharing once and keeps it for later runs."""
        if not needs_screen_share():
            return None
        if self.screen_capture is None:
            capture = self._create_screen_capture()
            capture.first_frame.connect(self._on_screen_share_started)
            # Queued, so a failure during start() is handled after the worker exists.
            capture.failed.connect(
                self._on_screen_capture_failed, Qt.ConnectionType.QueuedConnection
            )
            self.screen_capture = capture
            capture.start()
        return self.screen_capture

    def _create_screen_capture(self):
        """Offers screens and windows where possible, otherwise Qt's screen-only capture."""
        screen = QGuiApplication.primaryScreen()
        # Opt-in until it has passed a live test; screen capture through Qt is the proven path.
        if os.environ.get("SUBVISION_WINDOW_CAPTURE") != "1" or not helper_available():
            return ScreenShareCapture(screen, parent=self)
        geometry, ratio = screen.geometry(), screen.devicePixelRatio()
        capture = PortalCapture(
            (geometry.left(), geometry.top(), round(geometry.width() * ratio), round(geometry.height() * ratio)),
            max_fps=int(self.tuning.scan_fps),
            parent=self,
        )
        capture.cancelled.connect(self._on_screen_share_cancelled, Qt.ConnectionType.QueuedConnection)
        capture.resized.connect(self._on_shared_window_resized, Qt.ConnectionType.QueuedConnection)
        return capture

    def change_shared_window(self) -> None:
        """Drops the current share, then asks for a new one and the region on it."""
        if QApplication.activeModalWidget() is not None:
            return
        self.stop_translation(reset_ui=True)
        self._release_screen_capture()
        self.window_roi = None
        self.open_roi_selector()

    def _show_waiting_for_share(self) -> None:
        self.lbl_toggle_desc.setText(
            ui(
                "Waiting for screen sharing: choose your whole screen or a window.",
                "Ekran paylaşımı bekleniyor: tüm ekranınızı veya bir pencere seçin.",
            )
        )

    def _on_screen_share_cancelled(self) -> None:
        self._release_screen_capture()
        self.lbl_toggle_desc.setText(ui("Screen sharing cancelled.", "Ekran paylaşımı iptal edildi."))

    def _on_shared_window_resized(self) -> None:
        self.stop_translation(reset_ui=True)
        self.lbl_toggle_desc.setText(
            ui("The window changed size. Select the region again.", "Pencere boyutu değişti. Alanı yeniden seçin.")
        )

    def _window_roi_fits(self) -> bool:
        """A saved window region only applies to a window of the size it was drawn on."""
        roi = self.window_roi
        return bool(roi) and tuple(roi.get("frame", ())) == tuple(self.screen_capture.frame_size)

    def _pick_window_region(self) -> None:
        was_running = bool(self.worker is not None and self.worker.running)
        if was_running:
            self.toggle_translation()
        capture = self.screen_capture
        frame = capture.grab()
        if not frame.any():
            return
        roi = pick_region(frame, parent=self)
        if roi is not None and capture is self.screen_capture:
            self.window_roi = {**roi, "frame": [frame.shape[1], frame.shape[0]]}
            size = f"{roi['width']} × {roi['height']} px"
            self.lbl_roi_badge.setText(size)
            self.btn_select_roi.setText(ui(f" Select Region {size}", f" Alan Seç {size}"))
            self.lbl_toggle_desc.setText(
                ui("Window region selected. Press Start.", "Pencere alanı seçildi. Başlat'a basın.")
            )
            self.overlay.hide()  # still framing the old screen region
            self._save_settings()
        if was_running and self._window_roi_fits():
            self.toggle_translation()

    def _on_screen_share_started(self) -> None:
        if self.worker is not None:
            self.lbl_toggle_desc.setText(
                ui("Tight Fit · Live Capture Active", "Sıkı Hizalama · Canlı Yakalama Aktif")
            )
        else:
            self.lbl_toggle_desc.setText(
                ui("Tight Fit · Alt+Tab Protection", "Sıkı Hizalama · Alt+Tab Korumalı")
            )
        if self._select_region_after_share:
            self._select_region_after_share = False
            self.open_roi_selector()
        elif self._start_after_share:
            self._start_after_share = False
            self.toggle_translation()

    def _release_screen_capture(self) -> None:
        self._select_region_after_share = False
        self._start_after_share = False
        if self.screen_capture is not None:
            self.screen_capture.stop()
            self.screen_capture.deleteLater()
            self.screen_capture = None

    def _on_screen_capture_failed(self, err: str) -> None:
        self.stop_translation(reset_ui=True)
        self._release_screen_capture()
        QMessageBox.warning(self, ui("Screen Capture", "Ekran Yakalama"), ui(f"Screen capture failed:\n{err}", f"Ekran yakalama başarısız oldu:\n{err}"))

    def _on_audio_worker_error(self, err: str) -> None:
        if self.audio_worker is not None:
            self.audio_worker.stop()
            self._retire_worker(self.audio_worker)
            self.audio_worker = None
        self._reset_ui_to_stopped_state(ui(f"Couldn't start live audio: {err}", f"Canlı ses başlatılamadı: {err}"))
        QMessageBox.warning(self, ui("Live Audio (Whisper)", "Canlı Ses (Whisper)"), err)

    def stop_translation(self, reset_ui: bool = True) -> None:
        """Stops any active OCR or Live Audio translation worker safely."""
        self._stop_preview()
        if self.narrator is not None:
            self.narrator.stop()
        if self.worker is not None:
            w_ref = self.worker
            self.worker = None
            w_ref.stop()
            self._retire_worker(w_ref)
        self.ocr_debug_overlay.hide()
        # Sharing never started (e.g. the prompt was cancelled): ask again next time.
        if self.screen_capture is not None and not self.screen_capture.has_frame:
            self._release_screen_capture()
        if self.audio_worker is not None:
            a_ref = self.audio_worker
            self.audio_worker = None
            a_ref.stop()
            a_ref.wait(1500)
            self._retire_worker(a_ref)
        if reset_ui:
            self._reset_ui_to_stopped_state()

    def toggle_translation(self) -> None:
        if not self.translator.is_ready:
            return

        is_ocr_active = bool(self.worker and self.worker.running)
        is_audio_active = bool(self.audio_worker and self.audio_worker.isRunning())

        if is_ocr_active or is_audio_active:
            self.stop_translation(reset_ui=True)
        else:
            input_source = (
                self.combo_input_source.currentData()
                if hasattr(self, "combo_input_source")
                else "ocr"
            )
            window_roi = None
            if input_source != "audio":
                if self._start_after_share:
                    self._release_screen_capture()  # pressed again while waiting: ask again
                capture = self._ensure_screen_capture()
                if capture is not None and not capture.has_frame:
                    self._start_after_share = True
                    self._show_waiting_for_share()
                    return
                if capture is not None and capture.is_window:
                    if not self._window_roi_fits():
                        self._pick_window_region()
                        if not self._window_roi_fits():
                            return
                    window_roi = self.window_roi

            if window_roi is None:
                self.overlay.align_to_roi(self.roi)
                self.overlay.set_subtitle("")
                if not self.roi_selector.isVisible():
                    self.overlay.show()
            else:
                # The window's screen position is unknown, so the frame and subtitle can't be placed.
                self.overlay.set_subtitle("")
                self.overlay.hide()

            if input_source == "audio" and AudioCaptureTranslateWorker is not None:
                whisper_model = (
                    str(self.combo_whisper_model.currentData() or "tiny.en")
                    if hasattr(self, "combo_whisper_model")
                    else "tiny.en"
                )
                self.lbl_scene_tag.setText(ui(f"Live Audio · Whisper {whisper_model}", f"Canlı Ses · Whisper {whisper_model}"))
                self.audio_worker = AudioCaptureTranslateWorker(
                    translator=self.translator,
                    model_size=whisper_model,
                    cpu_threads=self.tuning.nmt_threads,
                    parent=self,
                )
                self.audio_worker.subtitle_updated.connect(self._on_subtitle_updated)
                self.audio_worker.subtitle_cleared.connect(self._on_subtitle_cleared)
                self.audio_worker.status_message.connect(
                    lambda msg: self.lbl_toggle_desc.setText(msg)
                )
                self.audio_worker.error_occurred.connect(self._on_audio_worker_error)
                self.audio_worker.start()
                self._set_engine_status(
                    ui(f"Live Audio ({whisper_model})", f"Canlı Ses ({whisper_model})"),
                    "#22C55E",
                    studio_badge=ui("LIVE", "CANLI"),
                    studio_badge_kind="live",
                )
            else:
                self.lbl_scene_tag.setText(ui(f"Live Capture · {self.tuning.scan_fps} FPS", f"Canlı Yakalama · {self.tuning.scan_fps} FPS"))
                self.worker = CaptureTranslateWorker(
                    ocr_engine=self.ocr_engine,
                    translator=self.translator,
                    roi=window_roi or self.roi,
                    scan_interval_sec=self.tuning.scan_interval_sec,
                    idle_scan_interval_sec=self.tuning.idle_scan_interval_sec,
                    target_filter=self._target_window,
                    capture=self._ensure_screen_capture(),
                    parent=self,
                )
                self.worker.skip_translation = self.chk_narrate.isChecked()
                self.worker.debug_ocr = self.chk_debug_ocr.isChecked()
                self.worker.ocr_debug.connect(self._on_ocr_debug)
                self.worker.subtitle_updated.connect(self._on_subtitle_updated)
                self.worker.subtitle_cleared.connect(self._on_subtitle_cleared)
                self.worker.target_focus_changed.connect(self._on_target_focus_changed)
                self.worker.status_tick.connect(
                    lambda msg: self.card_total.set_metric(self.card_total.lbl_val.text(), sub_text=msg)
                )
                self.worker.start()
                self._set_engine_status(
                    ui(f"Live ({self.tuning.scan_fps} FPS)", f"Canlı Aktif ({self.tuning.scan_fps} FPS)"),
                    "#22C55E",
                    studio_badge=ui("LIVE", "CANLI"),
                    studio_badge_kind="live",
                )

            if self._target_window and self._target_window.is_active and input_source != "audio":
                self.lbl_toggle_desc.setText(
                    self.i18n.t("target_app_active", target=self._target_window.short_label())
                )
            else:
                self.lbl_toggle_desc.setText(ui("Tight Fit · Live Capture Active", "Sıkı Hizalama · Canlı Yakalama Aktif"))
            self._set_toggle_button_style(active=True)
            if window_roi is not None:
                self.lbl_toggle_desc.setText(
                    ui("Window capture · translations show here only", "Pencere yakalama · çeviriler yalnızca burada görünür")
                )

    def _on_subtitle_updated(
        self,
        en_text: str,
        tr_text: str,
        ocr_ms: float,
        tr_ms: float,
        is_cached: bool,
        orig_line_h: int = 0,
        layout: Optional[dict] = None,
    ) -> None:
        # Not in audio mode: the narrator's voice would be captured and read again.
        if self.chk_narrate.isChecked() and self.audio_worker is None:
            self.overlay.set_subtitle("")
            self._stop_preview()
            self.narrator.say(en_text, (layout or {}).get("entries"))
            self.ocr_debug_overlay.show_narration(self.narrator.last_decision)
        elif self.screen_capture is not None and self.screen_capture.is_window:
            self.overlay.set_subtitle("")
        else:
            self.overlay.set_subtitle(
                tr_text,
                en_text,
                orig_line_h_px=orig_line_h,
                layout=layout if isinstance(layout, dict) else None,
            )
        # Narrated lines aren't translated, so the English takes the translation's place.
        translated = bool(tr_text)
        self.lbl_en_preview.setText(en_text if translated else "")
        self.lbl_tr_preview.setText(tr_text or en_text)

        total_ms = ocr_ms + tr_ms
        ocr_pct = int(min(100, (ocr_ms / 80.0) * 100)) if ocr_ms > 0 else 8
        nmt_pct = 5 if is_cached else int(min(100, (tr_ms / 140.0) * 100))
        tot_pct = int(min(100, (total_ms / 150.0) * 100))
        ctype = self.translator.active_compute_type.upper()

        self.card_ocr.set_metric(
            f"{ocr_ms:.1f} ms",
            sub_text=ui("RapidOCR ONNX · Frame Lock", "RapidOCR ONNX · Kare Kilidi"),
            bar_pct=ocr_pct,
        )
        if translated:
            self.card_nmt.set_metric(
                f"{tr_ms:.3f} ms" if is_cached else f"{tr_ms:.1f} ms",
                sub_text=ui("Cache / Glossary", "Önbellek / Sözlük")
                if is_cached
                else f"CTranslate2 {ctype} · {self.translator.cpu_threads} Thread",
                badge_text="CACHE" if is_cached else ctype,
                bar_pct=nmt_pct,
            )
        else:
            self.card_nmt.set_metric(
                "— ms",
                sub_text=ui("Skipped while narrating", "Seslendirme sırasında atlanır"),
                badge_text=ctype,
                bar_pct=0,
            )
        self.card_total.set_metric(
            f"{total_ms:.1f} ms",
            sub_text=ui("Below perception threshold (<150 ms)", "Anlık algı eşiği altı (<150 ms)")
            if total_ms < 150
            else ui("Real-time response", "Gerçek zamanlı yanıt"),
            badge_text="INSTANT" if is_cached else "REAL-TIME",
            bar_pct=tot_pct,
        )
        self._update_session_kpi()

        stamp = datetime.now().strftime("%H:%M:%S")
        entry = HistoryEntry(
            timestamp=stamp,
            en_text=en_text,
            tr_text=tr_text,
            elapsed_sec=max(0.0, time.monotonic() - self._session_start_ts),
        )
        self._history_entries.append(entry)
        tag = ui("CACHE", "ÖNBELLEK") if is_cached else ctype
        if not translated:
            tag = ui("NARRATED", "SESLENDİRİLDİ")
        card = self._create_history_card(stamp, total_ms, tag, en_text, tr_text)
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, tr_text or en_text)
        item.setData(Qt.ItemDataRole.UserRole + 1, entry)
        vp_w = self.list_history.viewport().width()
        avail_w = (vp_w - 16) if vp_w > 400 else max(520, self.width() - 84)
        card.resize(avail_w, 64)
        card_lay = card.layout()
        if card_lay is not None:
            card_lay.activate()
        hint_h = card.sizeHint().height()
        if card_lay is not None and card_lay.hasHeightForWidth():
            hint_h = max(hint_h, card_lay.totalHeightForWidth(avail_w))
        item.setSizeHint(QSize(avail_w, max(62, hint_h + 4)))
        self.list_history.insertItem(0, item)
        self.list_history.setItemWidget(item, card)
        if self.list_history.count() > 25:
            self.list_history.takeItem(self.list_history.count() - 1)
        self.btn_tab_history.setText(ui(f"History ({self.list_history.count()})", f"Geçmiş ({self.list_history.count()})"))

    @staticmethod
    def _create_history_card(
        stamp: str, total_ms: float, tag: str, en_text: str, tr_text: str
    ) -> QWidget:
        card = QWidget()
        card.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(3)

        lbl_meta = QLabel(f"{stamp}  ·  {total_ms:.1f} ms  ·  {tag}")
        lbl_meta.setStyleSheet("color: #71717A; font-size: 7.7pt; font-weight: 600;")
        lay.addWidget(lbl_meta)

        lbl_en = QLabel(en_text)
        lbl_en.setWordWrap(True)
        lbl_en.setStyleSheet("color: #A1A1AA; font-size: 8.7pt; font-weight: 500;")
        lay.addWidget(lbl_en)

        lbl_tr = QLabel(tr_text)
        lbl_tr.setWordWrap(True)
        lbl_tr.setStyleSheet("color: #FAFAFA; font-size: 9.5pt; font-weight: 700;")
        lay.addWidget(lbl_tr)

        return card

    def _on_debug_ocr_toggled(self, enabled: bool) -> None:
        if self.worker is not None:
            self.worker.debug_ocr = bool(enabled)
        if not enabled:
            self.ocr_debug_overlay.hide()

    def _on_ocr_debug(self, data) -> None:
        if not self.chk_debug_ocr.isChecked():
            return
        if self.screen_capture is not None and self.screen_capture.is_window:
            return  # the readout is placed beside a region on screen; a window has none
        roi = getattr(self.overlay, "_last_roi", None) or self.roi
        self.ocr_debug_overlay.set_region(roi)
        if data.get("status") == "EMPTY":
            self.ocr_debug_overlay.show_narration(None)
        self.ocr_debug_overlay.show_result(data)
        if not self.ocr_debug_overlay.isVisible():
            self.ocr_debug_overlay.show()

    def _on_subtitle_cleared(self) -> None:
        self.overlay.set_subtitle("")
        if self.narrator is not None:
            self.narrator.forget()

    def _on_voice_changed(self) -> None:
        voice = self.combo_voice.currentData()
        if voice and self.narrator is not None:
            self._voice = voice
            self.narrator.set_speak(self._voice_engines.speaker(voice))
            self._save_settings()

    def _chat_read(self) -> list:
        return [key for key, switch in self._chat_read_switches.items() if switch.isChecked()]

    def _apply_chat_read(self) -> None:
        if self.narrator is not None:
            self.narrator.read_kinds = set(self._chat_read())

    def _on_chat_read_changed(self, _checked: bool = False) -> None:
        self._apply_chat_read()
        self._save_settings()

    def _build_cast_controls(self, narr_lay: QVBoxLayout, make_setting_row) -> None:
        """Voices by skill, and by character from a game's voice file."""
        self.chk_skill_voices = FlatSwitch(ui("Use a voice for each skill", "Her beceri için ayrı ses kullan"))
        self.chk_skill_voices.setChecked(bool(self.settings.get("skill_voices_on", False)))
        narr_lay.addWidget(self.chk_skill_voices)
        saved = self.settings.get("skill_voices")
        saved = saved if isinstance(saved, dict) else {}
        skill_names = {
            "strength": ui("Strength", "Güç"),
            "dexterity": ui("Dexterity", "Çeviklik"),
            "constitution": ui("Constitution", "Dayanıklılık"),
            "intelligence": ui("Intelligence", "Zekâ"),
            "wisdom": ui("Wisdom", "Bilgelik"),
            "charisma": ui("Charisma", "Karizma"),
        }
        self.skill_voice_rows = QWidget()
        grid = QGridLayout(self.skill_voice_rows)
        grid.setContentsMargins(18, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, 200)
        grid.setColumnStretch(1, 1)
        self._skill_voice_combos: Dict[str, FlatComboBox] = {}
        self._skill_preview_buttons: Dict[str, QPushButton] = {}
        for row, skill in enumerate(SKILLS):
            grid.addWidget(QLabel(skill_names[skill]), row, 0)
            combo = FlatComboBox()
            combo.addItem(ui("Voice file, or skill check voice", "Ses dosyası veya beceri kontrolü sesi"), None)
            for voice in self._voices:
                combo.addItem(voice_label(voice), voice)
            combo.setCurrentIndex(max(0, combo.findData(saved.get(skill))))
            combo.setAccessibleName(skill_names[skill])
            combo.currentIndexChanged.connect(self._on_cast_changed)
            combo.activated.connect(lambda _index, s=skill: self._preview_skill(s))
            self._skill_voice_combos[skill] = combo
            grid.addWidget(combo, row, 1)
            description = f'{ui("Preview", "Dinle")}: {skill_names[skill]}'
            button = self._make_preview_button(description, None)
            button.clicked.disconnect()
            button.clicked.connect(lambda _checked=False, s=skill: self._preview_skill(s))
            self._skill_preview_buttons[skill] = button
            grid.addWidget(button, row, 2)
        narr_lay.addWidget(self.skill_voice_rows)

        self.combo_voice_pack = FlatComboBox()
        self.combo_voice_pack.addItem(ui("Off", "Kapalı"), "off")
        for pack in self.voice_packs.packs.values():
            self.combo_voice_pack.addItem(pack.name, pack.pack_id)
        self.combo_voice_pack.setCurrentIndex(
            max(0, self.combo_voice_pack.findData(self.settings.get("voice_pack", "off")))
        )
        self.combo_voice_pack.setToolTip(
            ui(
                "Gives characters their own voice for quoted speech, from a game's file in voice_packs.",
                "voice_packs içindeki oyun dosyasına göre karakterlerin tırnak içindeki sözlerine kendi sesini verir.",
            )
        )
        self.combo_voice_pack.currentIndexChanged.connect(self._on_cast_changed)
        narr_lay.addLayout(make_setting_row(ui("Character Voices", "Karakter Sesleri"), self.combo_voice_pack))
        self.chk_skill_voices.toggled.connect(self._on_cast_changed)
        self._update_cast_controls()
        if self.narrator is not None:
            self.narrator.cast = self._cast_voice

    def _update_cast_controls(self) -> None:
        chat = self.chk_dialogue_panel.isChecked()
        usable = chat and bool(self._voices)
        separate = self.chk_separate_voices.isChecked()
        self.chk_skill_voices.setVisible(separate)
        self.chk_skill_voices.setEnabled(usable)
        self.skill_voice_rows.setVisible(usable and separate and self.chk_skill_voices.isChecked())
        self.combo_voice_pack.setEnabled(usable)

    def _on_cast_changed(self, _value: object = None) -> None:
        self._update_cast_controls()
        self._save_settings()

    def _skill_voices(self) -> dict:
        return {k: c.currentData() for k, c in self._skill_voice_combos.items() if c.currentData()}

    def _installed(self, voice: Optional[str]) -> Optional[str]:
        return voice if voice and voice.partition("@")[0] in self._voices else None

    def _cast_voice(self, kind: str) -> Optional[str]:
        """A character's or skill's own voice; None leaves it to the voice for that type of text."""
        pack = self.voice_packs.packs.get(self.combo_voice_pack.currentData())
        group, _, name = kind.partition(":")
        if group == "say" and pack is not None:
            voice = pack.character_voice(name)
            if voice is None and name not in self._unvoiced:
                self._unvoiced.add(name)  # so it can be added to the voice file
                print(f"No voice in '{pack.name}' for speaker: {name}", file=sys.stderr)
            return self._installed(voice)
        if group == "checks" and name and self.chk_separate_voices.isChecked() and self.chk_skill_voices.isChecked():
            chosen = self._skill_voices().get(name) or (pack.skills.get(name) if pack else None)
            return self._installed(chosen)
        return None

    def _preview_skill(self, skill: str) -> None:
        voice = self._cast_voice(f"checks:{skill}") or self._chat_voices().get("checks")
        self._play_preview(voice, f"{skill.title()}, difficulty 12: success. Something catches your attention.")

    def _make_preview_button(self, description: str, kind: Optional[str]) -> QPushButton:
        button = QPushButton(ui("▶ Preview", "▶ Dinle"))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumHeight(30)
        button.setAccessibleName(description)
        button.setToolTip(description)
        button.setEnabled(bool(self._voices))
        button.clicked.connect(lambda _checked=False: self._preview_voice(kind))
        return button

    def _preview_voice(self, kind: Optional[str]) -> None:
        """Plays an example of this text type in the voice it would be read with."""
        if self.narrator is None:
            return
        voice = self._chat_voice_combos[kind].currentData() if kind else None
        self._play_preview(voice, PREVIEW_LINES[kind])

    def _play_preview(self, voice: Optional[str], text: str) -> None:
        if self.narrator is None:
            return
        self._stop_preview()
        self.narrator.stop()  # never two voices at once
        self._preview = self._voice_engines.speaker(voice or self._voice)(text)

    def _stop_preview(self) -> None:
        if self._preview is not None:
            self._preview.kill()
            self._preview.wait()
            self._preview = None

    def _chat_voices(self) -> dict:
        """Only the types given a voice of their own."""
        return {
            key: combo.currentData() for key, combo in self._chat_voice_combos.items() if combo.currentData()
        }

    def _apply_chat_voices(self) -> None:
        separate = self.chk_separate_voices.isChecked()
        for key, combo in self._chat_voice_combos.items():
            combo.setVisible(separate)
            if key in self._chat_preview_buttons:
                self._chat_preview_buttons[key].setVisible(separate)
        if self.narrator is not None:
            self.narrator.voices = self._chat_voices() if separate else {}
        if hasattr(self, "combo_voice_pack"):
            self._update_cast_controls()

    def _on_chat_voice_changed(self, _value: object = None) -> None:
        self._apply_chat_voices()
        self._save_settings()

    def _apply_dialogue_panel(self, enabled: bool) -> None:
        for widgets in ("_chat_voice_combos", "_chat_preview_buttons"):
            for widget in getattr(self, widgets, {}).values():
                widget.setEnabled(enabled and bool(self._voices))
        if hasattr(self, "chk_separate_voices"):
            self.chk_separate_voices.setEnabled(enabled and bool(self._voices))
        if hasattr(self, "combo_voice_pack"):
            self._update_cast_controls()
        for switch in getattr(self, "_chat_read_switches", {}).values():
            switch.setEnabled(enabled)
        self.ocr_engine.dialogue_panel = enabled
        self.ocr_engine.reset_state()
        if self.narrator is not None:
            self.narrator.stop()
            self.narrator.dialogue_panel = enabled
            # Reading a whole panel takes longer than 0.3 s, so wait longer for it to settle.
            self.narrator.settle_sec = 1.0 if enabled else 0.3

    def _on_dialogue_panel_toggled(self, enabled: bool) -> None:
        self._apply_dialogue_panel(enabled)
        self._save_settings()

    def _on_narrate_toggled(self, enabled: bool) -> None:
        if self.worker is not None:
            self.worker.skip_translation = enabled
        if enabled:
            self.overlay.set_subtitle("")
        elif self.narrator is not None:
            self.narrator.stop()
        self._save_settings()

    def run_sample_test(self) -> None:
        if not self.translator.is_ready:
            return
        if not self.roi_selector.isVisible() and not self.overlay.isVisible():
            self.overlay.show()
        category, sample_en = self._samples[self._sample_idx % len(self._samples)]
        self._sample_idx += 1
        self.lbl_scene_tag.setText(ui(f"Sample Scene · {category}", f"Örnek Sahne · {category}"))
        tr_text, tr_ms, is_cached = "", 0.0, False
        if not self.chk_narrate.isChecked() or self.audio_worker is not None:
            tr_text, tr_ms, is_cached = self.translator.translate_with_metrics(sample_en)
        self._on_subtitle_updated(sample_en, tr_text, 19.8, tr_ms, is_cached)

    def run_benchmark_suite(self) -> None:
        if not self.translator.is_ready:
            return
        if self.bench_worker and self.bench_worker.isRunning():
            return

        self.btn_benchmark.setEnabled(False)
        self.btn_benchmark.setText(ui(" Measuring...", " Ölçülüyor..."))
        self.bench_worker = BenchmarkWorker(
            self.ocr_engine, self.translator, self.hw_profile, parent=self
        )
        self.bench_worker.finished_report.connect(self._on_benchmark_finished)
        self.bench_worker.start()

    def _on_benchmark_finished(self, rep: dict) -> None:
        self.btn_benchmark.setEnabled(True)
        self.btn_benchmark.setText(ui(" Hardware Speed Test (Benchmark)", " Donanım Hız Testi Yap (Benchmark)"))

        self.card_ocr.set_metric(
            f"{rep['avg_ocr_ms']:.1f} ms",
            sub_text=ui(f"Frame Lock: {rep['pixel_lock_ms']:.2f} ms", f"Kare Kilidi: {rep['pixel_lock_ms']:.2f} ms"),
            bar_pct=int(min(100, (rep["avg_ocr_ms"] / 80.0) * 100)),
        )
        self.card_nmt.set_metric(
            f"{rep['avg_nmt_ms']:.1f} ms",
            sub_text=f"Cache Hit: {rep['cache_ms']:.4f} ms",
            bar_pct=int(min(100, (rep["avg_nmt_ms"] / 140.0) * 100)),
        )
        self.card_total.set_metric(
            f"{rep['total_cold_ms']:.1f} ms",
            sub_text=ui(f"Cached Total: {rep['total_cached_ms']:.1f} ms", f"Önbellekli Toplam: {rep['total_cached_ms']:.1f} ms"),
            bar_pct=int(min(100, (rep["total_cold_ms"] / 150.0) * 100)),
        )

        msg = (
            (
            ui(f"SubVision AI — Hardware Performance Report\n"
            f"─────────────────────────────────────────────────\n"
            f"CPU:  {rep['cpu_name']} ({rep['cores']})\n"
            f"Profile / Mode:  {self.tuning.effective_profile.upper()} · CTranslate2 {rep['compute_type']}\n\n"
            f"1. Static Frame Lock (Frame Diff Lock):  {rep['pixel_lock_ms']:.3f} ms\n"
            f"2. Fast Line Read (RapidOCR):  {rep['avg_ocr_ms']:.1f} ms\n"
            f"3. AI Translation ({rep['threads']} Thread):  {rep['avg_nmt_ms']:.1f} ms\n"
            f"4. Cache / Glossary Response:  {rep['cache_ms']:.4f} ms\n\n"
            f"Total Latency (New Subtitle):  {rep['total_cold_ms']:.1f} ms\n"
            f"Total Latency (Cached):  {rep['total_cached_ms']:.1f} ms\n"
            f"Graphics Card (VRAM) Load:  0 MB (100% CPU)", f"SubVision AI — Donanım Performans Raporu\n"
            f"─────────────────────────────────────────────────\n"
            f"İşlemci:  {rep['cpu_name']} ({rep['cores']})\n"
            f"Profil / Mod:  {self.tuning.effective_profile.upper()} · CTranslate2 {rep['compute_type']}\n\n"
            f"1. Sabit Kare Kilidi (Frame Diff Lock):  {rep['pixel_lock_ms']:.3f} ms\n"
            f"2. Hızlı Satır Okuma (RapidOCR):  {rep['avg_ocr_ms']:.1f} ms\n"
            f"3. Yapay Zeka Çeviri ({rep['threads']} Thread):  {rep['avg_nmt_ms']:.1f} ms\n"
            f"4. Önbellek / Sözlük Yanıtı:  {rep['cache_ms']:.4f} ms\n\n"
            f"Toplam Gecikme (Yeni Altyazı):  {rep['total_cold_ms']:.1f} ms\n"
            f"Toplam Gecikme (Önbellekli):  {rep['total_cached_ms']:.1f} ms\n"
            f"Ekran Kartı (VRAM) Yükü:  0 MB (%100 CPU)")
        )
        )
        QMessageBox.information(self, ui("Hardware Performance Report", "Donanım Performans Raporu"), msg)

    @staticmethod
    def _calc_dir_size_mb(path: str) -> float:
        if not path or not os.path.exists(path):
            return 0.0
        total = 0
        try:
            for root_d, _, files in os.walk(path):
                for fname in files:
                    try:
                        total += os.path.getsize(os.path.join(root_d, fname))
                    except Exception:
                        pass
        except Exception:
            pass
        return total / (1024.0 * 1024.0)

    def open_component_manager(self) -> None:
        """
        Uygulama ile birlikte indirilen bileşenleri (227 MB yapay zeka modeli,
        kullanıcı ayarları, önbellek ve çalışma ortamı) opsiyonel olarak sıfırlama
        veya dijital imzalı Kaldırma Yardımcısını (SubVisionAI-Uninstaller.exe) başlatma penceresi.
        """
        app_dir = get_app_base_dir()
        model_mb = self._calc_dir_size_mb(self.translator.model_dir)
        runtime_mb = self._calc_dir_size_mb(os.path.join(app_dir, "runtime"))

        dlg = QDialog(self)
        dlg.setWindowTitle(ui("SubVision AI — Components & Uninstall Manager", "SubVision AI — Bileşen ve Kaldırma Yöneticisi"))
        dlg.setWindowIcon(create_app_icon())
        dlg.setMinimumWidth(540)
        dlg.setStyleSheet(
            """
            QDialog {
                background-color: #0C0C0E;
                color: #FAFAFA;
            }
            QFrame#mgrCard {
                background-color: #141417;
                border: 1px solid #242429;
                border-radius: 10px;
            }
            """
        )

        v_main = QVBoxLayout(dlg)
        v_main.setContentsMargins(18, 16, 18, 16)
        v_main.setSpacing(12)

        card = QFrame()
        card.setObjectName("mgrCard")
        v_card = QVBoxLayout(card)
        v_card.setContentsMargins(16, 14, 16, 14)
        v_card.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(12)
        dlg_logo = QLabel()
        dlg_logo.setPixmap(create_app_pixmap(38))
        dlg_logo.setFixedSize(38, 38)
        hdr_row.addWidget(dlg_logo)

        lbl_h = QLabel(ui("Downloaded Components and Removal Options", "İndirilen Bileşenler ve Kaldırma Seçenekleri"))
        lbl_h.setStyleSheet("color: #FFFFFF; font-size: 11.5pt; font-weight: 700;")
        hdr_row.addWidget(lbl_h, stretch=1)
        v_card.addLayout(hdr_row)

        lbl_desc = QLabel(
            ui("Choose which installed components to clear below, or start the full uninstall wizard:", "Program ile birlikte yüklenen bileşenleri aşağıdan opsiyonel olarak seçip "
            "temizleyebilir veya tam kaldırma sihirbazını başlatabilirsiniz:")
        )
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("color: #94A3B8; font-size: 8.8pt;")
        v_card.addWidget(lbl_desc)

        chk_cache = QCheckBox(
            ui(f"1. Clear Translation Cache and History ({self.translator.cache_size} sentences)", f"1. Çeviri Önbelleği ve Geçmişi Temizle ({self.translator.cache_size} cümle)")
        )
        chk_cache.setChecked(True)
        v_card.addWidget(chk_cache)

        chk_settings = QCheckBox(
            ui("2. Reset Personal Settings and Region Calibration (user_settings.json)", "2. Kişisel Kullanıcı Ayarları ve Alan Kalibrasyonunu Sıfırla (user_settings.json)")
        )
        chk_settings.setChecked(False)
        v_card.addWidget(chk_settings)

        chk_model = QCheckBox(
            ui(f"3. Delete Downloaded AI Translation Model (models/opus-en-tr-ct2 — {model_mb:.1f} MB)", f"3. İndirilen Yapay Zeka Çeviri Modelini Sil (models/opus-en-tr-ct2 — {model_mb:.1f} MB)")
        )
        chk_model.setChecked(False)
        chk_model.setStyleSheet("color: #FACC15; font-weight: 600;")
        v_card.addWidget(chk_model)

        lbl_runtime_info = QLabel(
            ui(f"• Portable Runtime (runtime/): {runtime_mb:.1f} MB | Location: {app_dir}", f"• Taşınabilir Çalışma Ortamı (runtime/): {runtime_mb:.1f} MB  |  Konum: {app_dir}")
        )
        lbl_runtime_info.setWordWrap(True)
        lbl_runtime_info.setStyleSheet("color: #64748B; font-size: 8.2pt; padding-top: 4px;")
        v_card.addWidget(lbl_runtime_info)

        v_main.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        btn_clean = QPushButton(ui("Clear Selected Components", "Seçili Bileşenleri Temizle"))
        btn_clean.setStyleSheet(
            "QPushButton { background-color: #1C1C21; border: 1px solid #3F3F4A; color: #F59E0B; border-radius: 7px; padding: 7px 14px; font-weight: 600; }"
            "QPushButton:hover { background-color: #25252C; border-color: #F59E0B; }"
        )

        btn_uninst = QPushButton(ui("Open Full Uninstall Helper", "Tam Kaldırma Yardımcısını Aç"))
        btn_uninst.setStyleSheet(
            "QPushButton { background-color: #DC2626; border: 1px solid #DC2626; color: #FFFFFF; border-radius: 7px; padding: 7px 14px; font-weight: 600; }"
            "QPushButton:hover { background-color: #B91C1C; }"
        )

        btn_close = QPushButton(ui("Close", "Kapat"))
        btn_close.clicked.connect(dlg.reject)

        def _on_clean_clicked() -> None:
            if not (chk_cache.isChecked() or chk_settings.isChecked() or chk_model.isChecked()):
                QMessageBox.information(dlg, "SubVision AI", ui("Select at least one component to clear.", "Lütfen temizlemek için en az bir bileşen seçin."))
                return

            cleaned_items: List[str] = []
            if chk_cache.isChecked():
                self.translator.clear_cache()
                self._clear_history()
                self._update_session_kpi()
                cleaned_items.append(ui("Translation cache and dialogue history", "Çeviri önbelleği ve diyalog geçmişi"))

            if chk_settings.isChecked():
                for p in (CONFIG_PATH, CRASH_LOG_PATH, os.path.join(app_dir, "benchmark_results.json")):
                    if os.path.exists(p):
                        try:
                            os.remove(p)
                        except Exception:
                            pass
                cleaned_items.append(ui("User settings (user_settings.json)", "Kullanıcı ayarları (user_settings.json)"))

            if chk_model.isChecked():
                self.stop_translation(reset_ui=True)
                self.translator.unload()
                import shutil

                shutil.rmtree(self.translator.model_dir, ignore_errors=True)
                self.btn_toggle.setEnabled(False)
                self.lbl_model_status.setText(ui("●  Model Deleted", "●  Model Silindi"))
                cleaned_items.append(ui("Downloaded AI translation model (~227 MB)", "İndirilen yapay zeka çeviri modeli (~227 MB)"))

            QMessageBox.information(
                dlg,
                ui("SubVision AI — Cleared", "SubVision AI — Temizlendi"),
                ui("The selected components were cleared:\n• ", "Seçili bileşenler başarıyla temizlendi:\n• ") + "\n• ".join(cleaned_items),
            )
            dlg.accept()

        def _on_uninstaller_clicked() -> None:
            uninst_candidates = [
                os.path.join(app_dir, "SubVisionAI-Uninstaller.exe"),
                os.path.join(app_dir, "SubVisionAI.exe"),
                os.path.join(app_dir, "unins000.exe"),
            ]
            target_exe = next((p for p in uninst_candidates if os.path.exists(p)), None)
            if not target_exe:
                QMessageBox.information(
                    dlg,
                    "SubVision AI",
                    ui("SubVisionAI-Uninstaller.exe not found.\nTo build it: python scripts/build_exe.py", "SubVisionAI-Uninstaller.exe bulunamadı.\nDerlemek için: python scripts/build_exe.py"),
                )
                return

            ans = QMessageBox.question(
                dlg,
                ui("Full Uninstall Helper", "Tam Kaldırma Yardımcısı"),
                ui("This window will close so the Uninstall Helper (SubVisionAI-Uninstaller.exe) can delete the runtime files.\n\nStart the Uninstall Helper now?", "Kaldırma Yardımcısının (SubVisionAI-Uninstaller.exe) çalışma ortamı dosyalarını "
                "serbestçe silebilmesi için mevcut uygulama penceresi kapatılacak.\n\n"
                "Kaldırma Yardımcısını şimdi başlatmak istiyor musunuz?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                import subprocess

                args = [target_exe]
                if not target_exe.lower().endswith("unins000.exe"):
                    args.append("--uninstall")
                subprocess.Popen(args, cwd=app_dir)
                dlg.accept()
                self.close()

        btn_clean.clicked.connect(_on_clean_clicked)
        btn_uninst.clicked.connect(_on_uninstaller_clicked)

        btn_row.addWidget(btn_clean)
        btn_row.addWidget(btn_uninst)
        btn_row.addWidget(btn_close)
        v_main.addLayout(btn_row)

        dlg.exec()

    def _register_global_hotkeys(self) -> None:
        for sc in getattr(self, "_shortcuts", []):
            sc.setEnabled(False)
            sc.deleteLater()
        self._shortcuts = []

        roi_key = self._hotkeys.get("roi", "F7")
        toggle_key = self._hotkeys.get("toggle", "F8")
        sample_key = self._hotkeys.get("sample", "F9")

        if sys.platform == "win32":
            # Windows'ta GetAsyncKeyState hem odaklı hem arka planda çalıştığı için
            # QShortcut ile çift tetiklenme (F7/F8 double-fire) oluşmaması adına yalnızca Win32 polling kullanılır.
            self._vk_bindings = (
                (VK_FUNCTION_KEYS.get(roi_key, VK_F7), self.open_roi_selector),
                (VK_FUNCTION_KEYS.get(toggle_key, VK_F8), self.toggle_translation),
                (VK_FUNCTION_KEYS.get(sample_key, VK_F9), self.run_sample_test),
            )
            self._key_states = {vk: False for vk, _ in self._vk_bindings}
            if not hasattr(self, "_hotkey_timer"):
                self._hotkey_timer = QTimer(self)
                self._hotkey_timer.setInterval(45)
                self._hotkey_timer.timeout.connect(self._poll_global_hotkeys)
                self._hotkey_timer.start()
        else:
            self._shortcuts = [
                QShortcut(QKeySequence(roi_key), self, activated=self.open_roi_selector),
                QShortcut(QKeySequence(toggle_key), self, activated=self.toggle_translation),
                QShortcut(QKeySequence(sample_key), self, activated=self.run_sample_test),
            ]

    def _poll_global_hotkeys(self) -> None:
        if sys.platform != "win32":
            return
        if QApplication.activeModalWidget() is not None:
            return
        try:
            for vk, callback in getattr(self, "_vk_bindings", ()):
                is_down = bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
                if is_down and not self._key_states.get(vk, False):
                    self._key_states[vk] = True
                    callback()
                elif not is_down:
                    self._key_states[vk] = False
        except Exception:
            pass

    def closeEvent(self, event) -> None:
        if (
            not self._force_quit
            and self.tray_icon is not None
            and hasattr(self, "chk_minimize_tray")
            and self.chk_minimize_tray.isChecked()
        ):
            event.ignore()
            self.hide()
            return

        if hasattr(self, "_hotkey_timer"):
            self._hotkey_timer.stop()
        if hasattr(self, "_auto_profile_timer"):
            self._auto_profile_timer.stop()
        if hasattr(self, "loader_thread") and self.loader_thread.isRunning():
            self.loader_thread.wait(2000)
        if self._glossary_hub_thread and self._glossary_hub_thread.isRunning():
            self._glossary_hub_thread.wait(1500)
        if self.bench_worker and self.bench_worker.isRunning():
            self.bench_worker.wait(2000)
        if self._update_download_thread and self._update_download_thread.isRunning():
            self._update_download_thread.cancel()
            self._update_download_thread.wait(2000)
        self.stop_translation(reset_ui=False)
        for retired in list(self._retired_workers):
            if retired.isRunning():
                retired.wait(1200)
        self._retired_workers.clear()
        self._release_screen_capture()
        if self.update_thread and self.update_thread.isRunning():
            self.update_thread.wait(1000)
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.overlay.close()
        self.roi_selector.close()
        super().closeEvent(event)


def _install_crash_logger() -> None:
    _handling = {"active": False}

    def _handle_exception(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        if _handling["active"]:
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        _handling["active"] = True
        try:
            tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            try:
                with open(CRASH_LOG_PATH, "a", encoding="utf-8") as f:
                    f.write(f"\n[{datetime.now().isoformat()}]\n{tb_text}\n")
            except Exception:
                pass
            try:
                app = QApplication.instance()
                if app is not None and QThread.currentThread() == app.thread():
                    QMessageBox.critical(
                        None,
                        ui("SubVision AI — Unexpected Error", "SubVision AI — Beklenmeyen Hata"),
                        ui(f"The app hit an unexpected error:\n\n{exc_value}\n\nA detailed error log was written to:\n{CRASH_LOG_PATH}", f"Uygulama çalışırken beklenmeyen bir hata oluştu:\n\n{exc_value}\n\n"
                        f"Detaylı hata kaydı şuraya yazıldı:\n{CRASH_LOG_PATH}"),
                    )
            except Exception:
                pass
            sys.__excepthook__(exc_type, exc_value, exc_tb)
        finally:
            _handling["active"] = False

    sys.excepthook = _handle_exception


def _acquire_single_instance() -> Tuple[bool, object]:
    """
    Windows'ta Win32 Mutex, Linux/macOS'ta QLocalServer ile tek örnek (single-instance) kilidi sağlar.
    """
    if sys.platform == "win32":
        try:
            mutex_name = "SubVisionAI_TR_Subtitle_SingleInstance_Mutex_v2"
            mutex = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
            if ctypes.windll.kernel32.GetLastError() == 183:
                hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 9)
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
                return False, None
            return True, ("win32", mutex)
        except Exception:
            return True, None

    try:
        from PyQt6.QtNetwork import QLocalServer, QLocalSocket

        uid_suffix = f"_{os.getuid()}" if hasattr(os, "getuid") else ""
        server_name = f"SubVisionAI_SingleInstance_IPC_v2{uid_suffix}"
        probe = QLocalSocket()
        probe.connectToServer(server_name)
        if probe.waitForConnected(150):
            probe.write(b"SHOW\n")
            probe.flush()
            probe.waitForBytesWritten(150)
            probe.disconnectFromServer()
            return False, None

        server = QLocalServer()
        if hasattr(QLocalServer, "SocketOption"):
            server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(server_name):
            QLocalServer.removeServer(server_name)
            if not server.listen(server_name):
                return True, None
        return True, ("qt_ipc", server)
    except Exception:
        pass
    return True, None


def _release_single_instance(handle: object) -> None:
    if not handle or not isinstance(handle, tuple):
        return
    kind, obj = handle
    try:
        if kind == "win32" and obj:
            ctypes.windll.kernel32.CloseHandle(obj)
        elif kind == "qt_ipc" and obj:
            obj.close()
    except Exception:
        pass


def main():
    _install_crash_logger()

    app = QApplication(sys.argv)
    acquired, lock_handle = _acquire_single_instance()
    if not acquired:
        sys.exit(0)

    window = MainWindow()
    if isinstance(lock_handle, tuple) and lock_handle[0] == "qt_ipc" and lock_handle[1] is not None:
        serve_remote_commands(lock_handle[1], window)

    window.show()
    ret = app.exec()
    _release_single_instance(lock_handle)
    sys.exit(ret)


if __name__ == "__main__":
    main()
