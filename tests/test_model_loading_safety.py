"""Model files stay local, and loading one must not run code embedded in it."""
import os
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.ml_engine.inference_adapters import relationship_siamese


class OfflineDefaultTests(SimpleTestCase):
    def test_model_libraries_stay_offline_without_telemetry(self):
        for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
            with self.subTest(name=name):
                self.assertEqual(os.environ[name], "1")


class SiameseLoadingTests(SimpleTestCase):
    def test_the_state_dict_loads_tensors_only(self):
        with patch.object(relationship_siamese.torch, "load", return_value={}) as loader, \
                patch.object(relationship_siamese.SiameseNet, "load_state_dict"):
            relationship_siamese.RelationshipSiameseAdapter().load()
        self.assertIs(loader.call_args.kwargs["weights_only"], True)
