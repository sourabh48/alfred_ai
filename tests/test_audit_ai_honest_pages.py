"""HON-01 to HON-03: Diagnostics lists the services it left out, built-in tax figures carry the day a person checked them,
and Project details measures instead of starting from a typed-in percentage."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from alfred_ai.project_details import _progress
from alfred_ai.services.data_boundary import report
from apps.integrations.services.verified_intelligence import advisory_proof_contract_snapshot, verified_intelligence


class HonestPageTests(TestCase):
    def setUp(self):
        cache.clear()
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-honest-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(root)}))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.user = get_user_model().objects.create_superuser("synthetic-honest", password="unused-synthetic-pass-1")

    def test_services_that_were_missing_are_listed(self):
        names = " | ".join(row["service"] for row in report(self.user))
        for service in ("Career email", "ALFRED Link", "Notifications to your devices", "Home Assistant", "Backup key copy", "GitHub projects",
                        "Open-Meteo", "Nager.Date", "USGS", "NDMA", "World Bank", "Frankfurter", "Polymarket", "Protomaps", "Hugging Face"):
            self.assertIn(service, names)
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get("/settings/diagnostics/"), "this is all")

    def test_built_in_tax_figures_show_the_day_they_were_checked_not_today(self):
        for force in (False, True):  # a scheduled "refresh" reads no site either
            nps, ppf = verified_intelligence.nps_tax_reference(force=force).evidence, verified_intelligence.ppf_reference(force=force).evidence
            for evidence in (nps, ppf):
                self.assertTrue(evidence["built_in"])
                self.assertEqual((evidence["verified_at"], evidence["fetched_at"]), ("2026-11-06", ""))
                self.assertIn("Built into ALFRED; checked by hand on 2026-11-06", evidence["summary"])
        self.assertEqual(verified_intelligence.tax_regime_reference().evidence["verified_at"], "2026-10-01")

    def test_nothing_recorded_is_zero_percent(self):
        self.assertEqual([_progress(0, 420), _progress(210, 420), _progress(900, 420), _progress(3, 0)], [0, 48, 95, 0])  # 95 x 1/2 = 47.5
        self.client.force_login(self.user)
        payload = self.client.get("/api/project-details/").json()
        tracks = {track["title"]: track["progress"] for track in payload["learning_snapshot"]["tracks"]}
        self.assertEqual(tracks["Finance behavior learning"], 0)
        self.assertEqual(tracks["Vehicle maintenance learning"], 0)
        self.assertEqual(tracks["Career and market intelligence"], 0)
        self.assertNotIn("production_readiness", payload)

    def test_a_typed_in_list_is_not_scored_against_itself(self):
        snapshot = advisory_proof_contract_snapshot()
        self.assertNotIn("healthy", snapshot)
        self.assertIn("written by hand", snapshot["summary"])
