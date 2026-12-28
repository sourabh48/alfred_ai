"""ALFRED 3.0 stated preferences, decision cards and their history. Synthetic people and figures only."""
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import web_push
from apps.ml_engine.services import household, preferences
from tests.test_persistent_memory import SyntheticEmbeddings

EMPTY = {"suggestions": "", "diet": "", "avoid": "", "reserve": "", "caution": "", "quiet": None}


class Fixtures(TestCase):
    url = "/api/ai/preferences/"

    def setUp(self):
        cache.clear()
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-decisions-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(root)}))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-decider", country="India", monthly_income="80000", rent_or_emi="20000")
        self.other = users.create_user("synthetic-decider-other", country="India")
        self.client.force_login(self.owner)

    def send(self, action, fields, revision=None, url=None):
        url = url or self.url
        revision = self.client.get(url).json()["revision"] if revision is None else revision
        return self.client.post(url, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")


class PreferenceTests(Fixtures):
    def test_only_what_was_said_is_kept_with_its_day_and_only_for_that_person(self):
        self.assertEqual(set(self.client.get(self.url).json()["preferences"].values()), {None})
        self.assertEqual(preferences.known(self.owner), {})
        with patch("django.utils.timezone.localdate", return_value=timezone.localdate() - timedelta(days=9)):
            earlier = timezone.localdate().isoformat()
            self.send("save", EMPTY | {"caution": "careful", "reserve": "5,000", "avoid": "Mushrooms, brinjal, mushrooms", "quiet": [22, 7]})
        data = self.send("save", EMPTY | {"caution": "careful", "reserve": "6000", "avoid": "", "quiet": [22, 7]}).json()["preferences"]
        today = timezone.localdate().isoformat()
        self.assertEqual(data["caution"], {"value": "careful", "on": earlier})  # unchanged, so it keeps its day
        self.assertEqual(data["reserve"], {"value": "6000.00", "on": today})
        self.assertEqual((data["avoid"], data["diet"], data["quiet"]), (None, None, {"value": [22, 7], "on": earlier}))
        self.assertEqual(preferences.known(self.owner), {"caution": "careful", "reserve": Decimal("6000.00")})
        self.assertEqual(web_push.status(self.owner)["quiet"], [22, 7])  # one place for quiet hours
        self.client.force_login(self.other)
        self.assertEqual(set(self.client.get(self.url).json()["preferences"].values()), {None})

    def test_a_wrong_value_or_an_older_page_changes_nothing(self):
        self.send("save", EMPTY | {"diet": "vegan"})
        for wrong in ({"diet": "synthetic"}, {"reserve": "-1"}, {"quiet": [5, 5]}, {"quiet": "22-7"}, {"extra": 1}, {"suggestions": None}, {"avoid": 5}):
            with self.subTest(wrong=wrong):
                self.assertEqual(self.send("save", EMPTY | {"caution": "bold"} | wrong).status_code, 400)
        self.assertEqual(self.send("save", EMPTY, revision=0).status_code, 409)
        self.assertEqual(self.send("save", "text").status_code, 400)
        self.assertEqual(preferences.known(self.owner), {"diet": "vegan"})

    def test_remove_my_data_forgets_them(self):
        from apps.users.services import clear_user_fed_data
        self.send("save", EMPTY | {"caution": "bold", "quiet": [22, 7]})
        clear_user_fed_data(self.owner)
        self.assertEqual(set(self.client.get(self.url).json()["preferences"].values()), {None})

    def test_diet_and_foods_to_avoid_are_hard_rules_on_whole_words(self):
        clash = lambda stated, *foods: [food for food, _ in preferences.food_conflicts(stated, foods)]
        self.assertEqual(clash({}, "chicken", "milk"), [])  # nothing stated, nothing assumed
        self.assertEqual(clash({"diet": "vegetarian"}, "Boneless chicken", "eggs", "eggplant", "paneer"), ["Boneless chicken", "eggs"])
        self.assertEqual(clash({"diet": "vegan"}, "milk", "coconut milk", "peanut butter", "ghee"), ["milk", "ghee"])
        self.assertEqual(clash({"diet": "jain"}, "onions", "rice"), ["onions"])
        self.assertEqual(preferences.food_conflicts({"avoid": ["mushrooms"]}, ["Button mushroom"]), [("Button mushroom", "you avoid mushrooms")])

    def test_an_unreadable_vault_reads_as_nothing_said(self):
        with patch.object(preferences, "load", side_effect=RuntimeError("synthetic")), self.assertLogs(preferences.logger, "WARNING"):
            self.assertEqual(preferences.known(self.owner), {})
