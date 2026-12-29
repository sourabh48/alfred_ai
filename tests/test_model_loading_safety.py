"""Model files stay local."""
import os

from django.test import SimpleTestCase


class OfflineDefaultTests(SimpleTestCase):
    def test_model_libraries_stay_offline_without_telemetry(self):
        for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
            with self.subTest(name=name):
                self.assertEqual(os.environ[name], "1")
