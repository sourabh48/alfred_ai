"""A second person walks every page and API with the first person's record ids: nothing is shown, changed or linked."""
import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import FileField
from django.test import TestCase, override_settings
from django.urls import URLPattern, get_resolver
from django.utils import timezone

from apps.ml_engine.services import bills, consumer, decisions, home_lists, household, kitchen, life_events, outages, price_watch, publishing, voice_notes
from tests.synthetic_rows import MARK, owner_models, seed
from tests.test_bills import bill
from tests.test_household import money, thing
from tests.test_kitchen import item, recipe
from tests.test_l3_insurance import policy
from tests.test_l3_shopping import buy
from tests.test_persistent_memory import SyntheticEmbeddings

THEIRS, MINE, MISSING = 910001, 910002, 910003
NAMES = {"kind": ("expense", "investment", "loan", "bank_account", "budget", "career", "travel", "statement", "account", "profile"),
         "scope": ("statement_document", "investment_document", "loan_document", "loan_closure_document", "resume_document", "recruiter_document", "vehicle_document")}
SKIP = ("admin/", "logout/", "auth/", "accounts/", "health/", "media/", "api/users/profile/clear-data/")  # sign-out, sign-in elsewhere, and this person's own reset


def fill_private_lists(user):
    """One entry in each private list, made the way its page makes it. Lists the ids."""
    name = f"{MARK}{THEIRS}"
    for service, action, fields in (
            (household, "save_thing", thing(name=f"{name} thing")), (household, "save_money", money(person=f"{name} friend", given_on="2026-12-01")),
            (household, "save_card", {**dict.fromkeys(household.CARD, ""), "allergies": f"{name} allergy"}), (bills, "save_bill", bill(name=f"{name} bill")), (household, "save_policy", policy(insurer=f"{name} insurer")),
            (kitchen, "save_item", item(name=f"{name} milk")), (kitchen, "save_recipe", recipe(name=f"{name} kheer")),
            (voice_notes, "save_note", {"text": f"{name} note", "link": ""}), (decisions, "ask", {"kind": "afford", "what": f"{name} bicycle", "amount": "100", "months": ""}),
            (home_lists, "save", {"list": "selling", "values": {field["name"]: field["start"] for field in home_lists.LISTS["selling"]["fields"]} | {"name": f"{name} chair"}}),
            (price_watch, "save_buy", buy(name=f"{name} mixer")), (life_events, "save_event", {"kind": "other", "name": f"{name} move", "on": "", "currency": "INR", "goal": ""}),
            (consumer, "save", {**dict.fromkeys(consumer.FIELDS, ""), "item": f"{name} fan", "seller": name, "problem": name, "wish": "repair", "evidence": [], "closed": False}),
            (publishing, "save", {"title": f"{name} article", "issue": "", "due": "", "stage": "idea", "body": "", "notes": []}),
            (outages, "save", {"kind": "power", "on": timezone.localdate().isoformat(), "from": "", "to": "", "area": name, "note": ""})):
        service.change(user, action, fields, household.load(user)["revision"])
    data = household.load(user)
    return [key for part in ("things", "money", "bills", "pantry", "recipes", "voice", "decisions", "policies", "buys", "events", "complaints", "publish") for key in data[part]] + [*data["lists"]["selling"], *data["outages"]["cuts"]]


def routes(patterns=None, prefix=""):
    for item in get_resolver().url_patterns if patterns is None else patterns:
        path = prefix + str(item.pattern)
        if isinstance(item, URLPattern):
            yield path, item
        else:
            yield from routes(item.url_patterns, path)


def addresses(path, item, number):
    """The path with this record id in every id place, once for each kind of record it can name."""
    found = [path]
    for name, converter in item.pattern.converters.items():
        kind = {"IntConverter": "int", "PathConverter": "path"}.get(type(converter).__name__, "str")
        values = (number,) if kind == "int" else NAMES.get(name, (number,))
        found = [address.replace(f"<{kind}:{name}>", str(value)) for address in found for value in values]
    return ["/" + address for address in found]


def shape(user):
    return {f"{model.__name__} {row['id']}": row for model, path in owner_models().items() for row in model.objects.filter(**{path: user}).order_by("pk").values()}


def changes(before, after):
    return {key: {name: (before.get(key, {}).get(name), after.get(key, {}).get(name)) for name in {**before.get(key, {}), **after.get(key, {})}
                  if before.get(key, {}).get(name) != after.get(key, {}).get(name)} for key in {**before, **after} if before.get(key) != after.get(key)}


class OwnerOnlyWalkTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-walk-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault"), MEDIA_ROOT=str(root / "media"), ALFRED_API_ACCOUNT_LIMIT=100000,
                                            ALFRED_ABUSE_THROTTLE_DIR=str(root / "limits"),  # these calls must not use up the limits of the tests after it
                                           
                                            ALFRED_EXPENSIVE_ACCOUNT_LIMIT=100000, ALFRED_API_GLOBAL_LIMIT=100000, ALFRED_EXPENSIVE_GLOBAL_LIMIT=100000))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch.dict("os.environ", {"ALFRED_DATA_DIR": str(root)}))
        for name in ("socket.create_connection", "socket.getaddrinfo", "socket.socket.connect"):
            self.enterContext(patch(name, side_effect=OSError("no network in this test")))
        users = get_user_model().objects
        self.first, self.second = users.create_user("synthetic-first", first_name=f"{MARK}{THEIRS}"), users.create_user("synthetic-second")
        self.theirs, self.mine = seed(self.first, THEIRS), seed(self.second, MINE)
        self.private = fill_private_lists(self.first)
        # A family link would allow some sharing on purpose; this walk is about strangers.
        from apps.family.models import FamilyAccountLink
        FamilyAccountLink.objects.all().delete()
        from apps.integrations.models import VerifiedExternalInsight
        VerifiedExternalInsight.objects.update(stale_after=timezone.now() + timedelta(days=1))  # its age marks it old, whoever looks
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.second)
        self.client.raise_request_exception = False

    def bodies(self):
        """One body for each kind of record: my own values, but every link points at the other person's record."""
        for model, row in self.mine.items():
            values = {}
            for field in model._meta.concrete_fields:
                if field.is_relation and field.related_model is not get_user_model():
                    values[field.name] = values[field.attname] = THEIRS
                elif not field.is_relation and not isinstance(field, FileField):
                    values[field.name] = field.value_to_string(row) if field.get_internal_type() != "JSONField" else getattr(row, field.name)
            values.pop("id", None)
            yield model, json.dumps(values, default=str)

    def test_no_page_or_api_shows_changes_or_links_another_persons_record(self):
        before, lists, shown = shape(self.first), household.load(self.first), []
        ids = json.dumps({**{name: THEIRS for name in ("id", "pk", "loan", "loan_id", "account", "account_id", "bank_account", "document_id", "upload_id", "plan_id", "session_id", "photo_id",
                                                       "vehicle_id", "evidence_id", "analysis_id", "resume_id", "investment_id", "target_id", "expense_id", "transaction_id", "card")},
                          "ids": [THEIRS], "resume_ids": [THEIRS], "loan_ids": [THEIRS], "investments": [THEIRS], "older": THEIRS, "newer": THEIRS})

        def visit(method, address, body=None):
            with transaction.atomic():  # a refused write must not end the test's own transaction
                response = getattr(self.client, method)(address, body, content_type="application/json") if body else getattr(self.client, method)(address)
            content = b"".join(response.streaming_content) if response.streaming else response.content
            if f"{MARK}{THEIRS}".encode() in content:
                shown.append(f"{method} {address}")

        walked = [(path, item) for path, item in routes() if not path.startswith(SKIP)]
        for path, item in walked:
            for address in addresses(path, item, THEIRS):
                visit("get", address)
                if item.pattern.converters:
                    for method in ("post", "put", "patch"):
                        visit(method, address, ids)
                    visit("delete", address)
                else:
                    visit("post", address, ids)
                    visit("get", f"{address}?" + "&".join(f"{name}={THEIRS}" for name in ("account", "bank_account", "bike", "bike_profile", "resume_id", "document_id", "session", "plan",
                                                                                            "loan", "transaction_id", "user", "user_id")))
        self.assertEqual(shown, [])
        self.assertEqual(changes(before, shape(self.first)), {})
        self.assertEqual(household.load(self.first), lists)

        for path, item in walked:
            view = getattr(item.callback, "view_class", None) or getattr(item.callback, "cls", None)
            model = getattr(getattr(getattr(view, "serializer_class", None), "Meta", None), "model", None)
            for kind, body in self.bodies():
                if kind is model:
                    for address in addresses(path, item, MINE):
                        for method in ("patch", "put") if item.pattern.converters else ("post",):
                            visit(method, address, body)
                        for field, value in json.loads(body).items():
                            if value == THEIRS and item.pattern.converters:
                                visit("patch", address, json.dumps({field: value}))
        self.assertEqual(shown, [])
        self.assertEqual(changes(before, shape(self.first)), {})
        self.assertEqual(household.load(self.first), lists)
        crossed = [f"{model.__name__}.{field.name}" for model, path in owner_models().items() for field in model._meta.concrete_fields
                   if field.is_relation and field.related_model in owner_models()
                   and model.objects.filter(**{path: self.second}).filter(**{f"{field.name}__{owner_models()[field.related_model]}": self.first}).exists()]
        self.assertEqual(crossed, [])

    def test_the_private_lists_are_read_and_changed_by_their_owner_only(self):
        before, mark = household.load(self.first), f"{MARK}{THEIRS}".encode()
        self.assertEqual(len(self.private), 14)
        pages = ("/household/", "/household/lists/", "/household/kitchen/", "/household/shopping/", "/household/notes/", "/rights/", "/publishing/", "/bills/", "/display/",
                 "/api/display/?parts=today,alarms,trip,soon,lists,briefing&details=1")
        for address in pages + tuple(f"/api/ai/{name}/" for name in ("household", "home-lists", "bills", "kitchen", "voice-notes", "decisions", "preferences", "card-rewards", "tax-filing", "shopping", "commute", "events",
                                                                     "complaints", "publishing", "outages", "leave", "family-calendar", "photo-frame")):
            with self.subTest(address=address):
                self.assertNotIn(mark, self.client.get(address).content)
        paid, none = {"amount": "1", "on": "2026-12-01"}, {}
        for name, actions in {
                "household": {"save_thing": thing(), "remove_thing": none, "save_money": money(given_on="2026-12-01"), "repay_money": paid, "remove_money": none, "save_policy": policy(), "remove_policy": none},
                "bills": {"save_bill": bill(), "pay_bill": paid, "unpay_bill": none, "remove_bill": none, "set_units": {"due": "2026-12-01", "units": "1"}, "save_slabs": {"slabs": ""}},
                "kitchen": {"save_item": item(), "move_item": {"kind": "used", "amount": "1", "unit": "l", "cause": "", "best_before": ""}, "remove_item": none, "save_recipe": recipe(), "remove_recipe": none},
                "voice-notes": {"save_note": {"text": "Synthetic", "link": ""}, "link_note": {"link": ""}, "remove_note": none},
                "decisions": {"acknowledge": none, "dismiss": none, "choose": {"option": "buy"}, "done": {"outcome": ""}, "remove": none, "recalculate": none},
                "home-lists": {"remove": {"list": "selling"}}, "shopping": {"remove_buy": none}, "events": {"remove_event": none, "add_step": {"text": "x"}}, "complaints": {"remove": none, "write_letter": none},
                "publishing": {"remove": none, "lay_out": none}, "outages": {"remove": none}}.items():
            for action, fields in actions.items():
                for identity in self.private:
                    body = {"action": action, "revision": household.load(self.second)["revision"], "fields": {"id": identity, **fields}}
                    response = self.client.post(f"/api/ai/{name}/", body, content_type="application/json")
                    self.assertEqual(response.status_code, 400, (name, action))
                    self.assertNotIn(mark, response.content)
        self.assertEqual(self.client.get(f"/api/ai/bills/{self.private[2]}/code/").status_code, 400)
        self.assertEqual(household.load(self.first), before)

    def test_a_bad_address_method_or_body_is_refused_and_never_a_server_error(self):
        broken = {}
        bodies = ("{", "[]", "7", "null", "{}", '{"id": "x"}', '{"id": [1]}', '{"scope": "zqx", "id": 1}', '{"scope": ["zqx"], "id": 1}', '{"action": ["zqx"]}')
        for path, item in routes():
            if path.startswith(SKIP):
                continue
            wrong = [address.replace(NAMES["scope"][0], "zqx") for address in addresses(path, item, MINE)[:1] if "<str:scope>" in path]
            for address in dict.fromkeys(wrong + addresses(path, item, MINE) + addresses(path, item, MISSING)):
                refused = set()  # a method that is not allowed needs no more bodies
                for method, body in [("GET", ""), ("DELETE", ""), *((method, body) for method in ("POST", "PUT", "PATCH") for body in bodies)]:
                    if method in refused:
                        continue
                    with transaction.atomic():
                        response = self.client.generic(method, address, body, content_type="application/json")
                    if response.status_code == 405:
                        refused.add(method)
                    if response.status_code == 500:
                        broken.setdefault(f"{method} {address}", {})[body] = repr(response.exc_info[1])[:120] if getattr(response, "exc_info", None) else ""
                    elif wrong and address == wrong[0]:
                        self.assertIn(response.status_code, (400, 405), f"{method} {address}")
                    if response.streaming:
                        response.close()
        self.assertEqual(broken, {})
        for scope in NAMES["scope"]:
            for address in ("resolve", "retry"):
                response = self.client.post(f"/api/documents/review-queue/{address}/", {"scope": scope, "id": MISSING}, content_type="application/json")
                self.assertEqual(response.status_code, 404, f"{address} {scope}")
        for method in ("GET", "POST"):
            self.assertEqual(self.client.generic(method, f"/api/investments/{MINE}/instalments/{MINE}/").status_code, 405)
        for address in ("documents/review-queue/retry/", "operational/logs/client/", "settings/mailbox/", "loans/consolidate/"):
            for body in ("{", "[]"):
                response = self.client.post(f"/api/{address}", body, content_type="application/json")
                self.assertEqual((response.status_code, "detail" in response.json()), (400, True), address)
