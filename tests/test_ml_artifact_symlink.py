"""The one model-file check that needs permission to create file symlinks; the rest of test_ml_artifact_trust runs in CI."""
from django.test import TestCase

from apps.ml_engine.core.alfred_router import alfred_router
from tests import test_ml_artifact_trust as trust

DECLINED = trust.DECLINED


class ArtifactSymlinkTests(TestCase):
    setUp, train, file = (getattr(trust.ArtifactTrustTests, name) for name in ("setUp", "train", "file"))

    def test_file_symlink_is_refused(self):
        state = self.train()
        outside = self.root / "elsewhere"
        outside.mkdir()
        (outside / "model.json").write_bytes(self.file().read_bytes())
        symbolic = self.root / "ml_models" / "alfred" / "relationship_model" / "symbolic.json"
        try:
            symbolic.symlink_to(outside / "model.json")
        except OSError:
            self.skipTest("This Windows account may not create file symlinks; the folder link test still ran.")
        state.artifact_path = str(symbolic)
        state.save()
        self.assertEqual(alfred_router.route("relationship", {}), DECLINED)
