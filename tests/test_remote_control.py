import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtNetwork import QLocalServer

from subvision.remote_control import handle_command, serve

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "subvision_ctl.py")


class TestCommands(unittest.TestCase):
    def test_each_command_runs_its_action(self):
        for message, method in (
            (b"toggle\n", "toggle_translation"),
            (b"select-region\n", "open_roi_selector"),
            (b"sample\n", "run_sample_test"),
        ):
            window = mock.MagicMock()
            handle_command(window, message)
            getattr(window, method).assert_called_once()
            window._restore_from_tray.assert_not_called()

    def test_a_second_launch_still_shows_the_window(self):
        for message in (b"SHOW\n", b"", b"nonsense"):
            window = mock.MagicMock()
            handle_command(window, message)
            window._restore_from_tray.assert_called_once()
            window.toggle_translation.assert_not_called()


@unittest.skipUnless(sys.platform.startswith("linux"), "the control script is for Linux shortcuts")
class TestControlScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def run_script(self, command, name):
        return subprocess.Popen(
            [sys.executable, SCRIPT, command],
            env={**os.environ, "SUBVISION_SOCKET_NAME": name},
            stderr=subprocess.PIPE,
        )

    def test_script_reaches_the_running_app(self):
        name = f"SubVisionAI_test_{os.getpid()}"
        server, window = QLocalServer(), mock.MagicMock()
        QLocalServer.removeServer(name)
        self.assertTrue(server.listen(name))
        self.addCleanup(server.close)
        serve(server, window)
        process = self.run_script("toggle", name)
        deadline = time.monotonic() + 5
        while not window.toggle_translation.called and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertEqual(process.wait(5), 0, process.stderr.read())
        process.stderr.close()
        window.toggle_translation.assert_called_once()

    def test_script_says_when_the_app_is_not_running(self):
        process = self.run_script("toggle", "SubVisionAI_test_nobody")
        _, error = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"isn't running", error)


if __name__ == "__main__":
    unittest.main()
