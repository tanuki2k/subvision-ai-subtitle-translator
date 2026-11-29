import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from subvision.narrator import VoiceEngines, kokoro_threads


class TestKokoroThreads(unittest.TestCase):
    def test_at_most_eight_and_never_more_than_the_physical_cores(self):
        for cores, threads in ((1, 1), (2, 2), (4, 4), (6, 6), (8, 8), (16, 8), (64, 8), (0, 1)):
            self.assertEqual(kokoro_threads(cores), threads, cores)

    def test_the_model_is_loaded_once_with_that_limit(self):
        session, kokoro = mock.MagicMock(), mock.MagicMock()
        kokoro.Kokoro.from_session.return_value.create.return_value = (np.zeros(10), 24000)
        with mock.patch.dict(sys.modules, {"kokoro_onnx": kokoro}), mock.patch(
            "onnxruntime.InferenceSession", session
        ), mock.patch(
            "subvision.narrator.detect_hardware_profile", lambda: SimpleNamespace(physical_cores=6)
        ), tempfile.TemporaryDirectory() as folder:
            engines = VoiceEngines(folder)
            for number in range(2):
                engines._synthesize("bm_george", "Hello.", os.path.join(folder, f"{number}.wav"))
        session.assert_called_once()
        model, options = session.call_args.args
        self.assertEqual(model, os.path.join(folder, "kokoro-v1.0.onnx"))
        self.assertEqual(options.intra_op_num_threads, 6)
        self.assertEqual(session.call_args.kwargs["providers"], ["CPUExecutionProvider"])
        kokoro.Kokoro.from_session.assert_called_once_with(
            session.return_value, os.path.join(folder, "voices-v1.0.bin")
        )


if __name__ == "__main__":
    unittest.main()
