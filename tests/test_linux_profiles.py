import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

import main as studio_main
from subvision.profiles import ProfileManager, guess_game, match_running, running_programs

EBB = "S:\\steamapps\\common\\Esoteric Ebb\\Esoteric Ebb.exe"
BG3 = "S:\\steamapps\\common\\Baldurs Gate 3\\bin\\bg3.exe"


class FakeProc:
    def __init__(self, test):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.root = folder.name

    def add(self, pid, argv0, start):
        os.makedirs(os.path.join(self.root, str(pid)))
        with open(os.path.join(self.root, str(pid), "cmdline"), "wb") as f:
            f.write(argv0.encode() + b"\0--flag\0")
        fields = ["S"] + ["0"] * 18 + [str(start)]
        with open(os.path.join(self.root, str(pid), "stat"), "w") as f:
            f.write(f"{pid} (a name) with brackets) " + " ".join(fields))


class TestRunningPrograms(unittest.TestCase):
    def setUp(self):
        self.proc = FakeProc(self)
        self.proc.add(10, "c:\\windows\\system32\\steam.exe", 900)
        self.proc.add(11, BG3, 100)
        self.proc.add(12, EBB, 500)
        self.proc.add(13, "/usr/bin/vlc", 50)
        os.makedirs(os.path.join(self.proc.root, "self"))
        os.makedirs(os.path.join(self.proc.root, "99"))  # a process that has just ended

    def test_newest_first_with_windows_paths_understood(self):
        names = [name for name, _path in running_programs(self.proc.root)]
        self.assertEqual(names, ["steam.exe", "Esoteric Ebb.exe", "bg3.exe", "vlc"])

    def test_the_most_recently_started_match_wins(self):
        profiles = ProfileManager(
            {"BG3": {"process_name": "bg3.exe"}, "Ebb": {"process_name": "esoteric ebb.exe"}}
        )
        self.assertEqual(match_running(profiles, running_programs(self.proc.root)), "esoteric ebb.exe")
        self.assertIsNone(match_running(ProfileManager({}), running_programs(self.proc.root)))

    def test_suggested_game_skips_windows_system_programs(self):
        self.assertEqual(guess_game(running_programs(self.proc.root)), "Esoteric Ebb.exe")
        self.assertEqual(guess_game([("vlc", "/usr/bin/vlc")]), "")


class TestProfilesInTheApp(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        config = os.path.join(folder.name, "settings.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump({}, f)
        for patcher in (
            mock.patch.object(studio_main, "CONFIG_PATH", config),
            mock.patch.object(QThread, "start", lambda *a, **k: None),
            mock.patch.object(studio_main, "unavailable_reason", lambda *a: None),  # all voices
            mock.patch.object(studio_main, "Narrator"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = studio_main.MainWindow()
        self.addCleanup(self.window.deleteLater)

    def set_narration(self, narrate, voice, chat_log):
        w = self.window
        w.chk_narrate.setChecked(narrate)
        w.combo_voice.setCurrentIndex(w.combo_voice.findData(voice))
        w.chk_dialogue_panel.setChecked(chat_log)

    def narration(self):
        w = self.window
        return (w.chk_narrate.isChecked(), w.combo_voice.currentData(), w.chk_dialogue_panel.isChecked())

    def save(self, name, process=""):
        with mock.patch.object(
            studio_main.QInputDialog, "getText", side_effect=[(name, True), (process, True)]
        ):
            self.window._on_save_profile_clicked()

    def choose(self, name):
        self.window.combo_profile.setCurrentIndex(self.window.combo_profile.findData(name))

    def test_narration_is_saved_and_restored(self):
        self.set_narration(True, "am_michael", True)
        self.save("RPG")
        self.set_narration(False, "bf_emma", False)
        self.save("Film")
        self.choose("RPG")
        self.assertEqual(self.narration(), (True, "am_michael", True))
        self.assertTrue(self.window.narrator.dialogue_panel)
        self.choose("Film")
        self.assertEqual(self.narration(), (False, "bf_emma", False))

    def test_older_profiles_leave_narration_alone(self):
        self.window.profile_manager.profiles["Old"] = {"ocr_mode": "full_ocr"}
        self.window._refresh_profile_combo()
        self.set_narration(True, "am_michael", True)
        self.choose("Old")
        self.assertEqual(self.narration(), (True, "am_michael", True))

    def test_a_switch_is_announced(self):
        self.save("RPG", "bg3.exe")
        self.save("Other")
        tray = self.window.tray_icon = mock.MagicMock()
        self.choose("RPG")  # by hand: shown in the app, no desktop notification
        self.assertIn("RPG", self.window.lbl_toggle_desc.text())
        tray.showMessage.assert_not_called()
        self.choose("Other")
        with mock.patch.object(studio_main.sys, "platform", "linux"), mock.patch.object(
            studio_main, "running_programs", lambda: [("bg3.exe", BG3)]
        ):
            self.window._check_foreground_profile()
            self.window._check_foreground_profile()  # nothing changed: say it once
        tray.showMessage.assert_called_once()
        self.assertIn("RPG", tray.showMessage.call_args.args[1])
        self.assertIn("RPG", self.window.lbl_toggle_desc.text())

    def test_linux_switches_when_the_game_starts_and_again_after_a_restart(self):
        self.set_narration(True, "am_michael", True)
        self.save("RPG", "bg3.exe")
        self.save("Other")
        programs = []
        with mock.patch.object(studio_main.sys, "platform", "linux"), mock.patch.object(
            studio_main, "running_programs", lambda: programs
        ):
            check = self.window._check_foreground_profile
            check()
            self.assertEqual(self.window.combo_profile.currentData(), "Other")
            programs.append(("bg3.exe", BG3))
            check()
            self.assertEqual(self.window.combo_profile.currentData(), "RPG")
            self.choose("Other")  # a manual choice stays while the game keeps running
            check()
            self.assertEqual(self.window.combo_profile.currentData(), "Other")
            programs.clear()
            check()
            programs.append(("bg3.exe", BG3))
            check()
            self.assertEqual(self.window.combo_profile.currentData(), "RPG")


if __name__ == "__main__":
    unittest.main()
