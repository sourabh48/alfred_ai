"""ALFRED 3.0 photo frame (L3-FRAME). Pictures are drawn here; people and trips are synthetic."""
import io
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image

from apps.ml_engine.services import household, photo_frame
from apps.mobility.models import TravelPlan, TripPhoto
from tests.test_persistent_memory import SyntheticEmbeddings

URL, WALL = "/api/ai/photo-frame/", "/api/display/?parts=frame"


def drawn(colour="red", size=(3000, 1500), **save):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, save.pop("format", "JPEG"), **save)
    return out.getvalue()


class PhotoFrameTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-frame-synthetic-"))).resolve()
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "vault"), MEDIA_ROOT=str(self.root / "media")))
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "local"), "APPDATA": str(self.root / "roaming")}))  # Temp itself is in there
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        cache.clear()
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-frame-owner"), users.create_user("synthetic-frame-other")
        self.client.force_login(self.owner)
        self.trip = TravelPlan.objects.create(user=self.owner, title="Synthetic hills", destination="Synthetic Hills")
        self.photos = [self.photo(self.owner, self.trip) for _ in range(2)]
        self.folder = self.root / "photos"
        self.folder.mkdir()

    def photo(self, user, trip):
        photo = TripPhoto(user=user, travel_plan=trip, caption="Private caption")
        photo.image.save("synthetic.jpg", ContentFile(drawn()))
        return photo

    def send(self, action, fields, **extra):
        body = {"action": action, "fields": fields, "revision": household.load(self.owner)["revision"]}
        return self.client.post(URL, body, content_type="application/json", **extra)

    def wall(self):
        return self.client.get(WALL).json()["parts"]["frame"]["photos"]

    def status(self, identity, query=""):
        return self.client.get(f"/display/photo/{identity}/{query}").status_code

    def test_nothing_shows_until_a_trip_is_ticked_and_a_hidden_or_deleted_picture_leaves_at_once(self):
        first, second = (f"t{photo.pk}" for photo in self.photos)
        self.assertEqual((self.wall(), self.status(first)), ([], 404))
        page = self.send("trips", {"trips": [self.trip.pk]}).json()
        self.assertEqual(page["trips"], [{"id": self.trip.pk, "title": "Synthetic hills", "count": 2, "on": True}])
        self.assertEqual(set(self.wall()), {first, second})
        self.assertNotIn("Private caption", self.client.get(WALL).content.decode())
        self.send("hide", {"id": first})
        self.assertEqual((self.wall(), self.status(first), self.status(first, "?small=1")), ([second], 404, 200))
        self.send("show", {"id": first})
        self.assertEqual(self.status(first), 200)
        self.photos[1].delete()
        self.assertEqual((self.wall(), self.status(second)), ([first], 404))
        self.send("trips", {"trips": []})
        self.assertEqual((self.wall(), self.status(first)), ([], 404))

    def test_a_picture_is_redrawn_smaller_without_camera_data(self):
        exif = Image.Exif()
        exif[271], exif[274] = "Synthetic camera", 6  # held upright: the stored 3000 x 1500 is seen as 1500 x 3000
        (self.folder / "a.jpg").write_bytes(drawn(exif=exif))
        key = self.send("folder", {"path": str(self.folder)}).json()["pictures"][0]["id"]
        response = self.client.get(f"/display/photo/{key}/")
        self.assertEqual((response["Content-Type"], response["Cache-Control"]), ("image/jpeg", "no-store, private"))
        self.assertNotIn(b"Synthetic camera", response.content)
        self.assertEqual(Image.open(io.BytesIO(response.content)).size, (960, 1920))
        self.assertEqual(Image.open(io.BytesIO(self.client.get(f"/display/photo/{key}/?small=1").content)).size, (120, 240))

    def test_only_pictures_directly_in_the_folder_count(self):
        (self.folder / "good.png").write_bytes(drawn(size=(20, 10), format="PNG"))
        (self.folder / "fake.jpg").write_text("<script>not a picture</script>")
        (self.folder / ".hidden.jpg").write_bytes(drawn())
        (self.folder / "notes.txt").write_text("private")
        (self.folder / "inner").mkdir()
        (self.folder / "inner" / "deep.jpg").write_bytes(drawn())
        page = self.send("folder", {"path": str(self.folder)}).json()
        self.assertEqual(page["found"], 2)  # the fake one is only found out when it is opened
        self.assertEqual(sorted(self.status(row["id"]) for row in page["pictures"]), [200, 404])
        self.assertNotIn("good.png", str(page["pictures"]))
        (self.folder / "good.png").unlink()
        self.assertEqual(len(self.wall()), 1)
        for path in ("..%2Fnotes.txt", "notes.txt", "f" + "0" * 24, "t999999", "tx"):
            self.assertEqual(self.status(path), 404, path)

    def test_a_link_or_a_place_outside_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "secret.jpg").write_bytes(drawn())
        (self.folder / "own.jpg").write_bytes(drawn())
        link = self.root / "linked"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
        self.addCleanup(lambda: link.is_junction() and link.rmdir())
        for path in (str(link), "photos", r"\\server\share", "C:\\", str(Path.home()), str(self.folder / "missing"), "D:\\" + "x" * 400):
            self.assertEqual(self.send("folder", {"path": path}).status_code, 400, path)
        self.send("folder", {"path": str(self.folder)})
        self.assertEqual(len(self.wall()), 1)
        (self.folder / "own.jpg").unlink()
        self.folder.rmdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.folder), str(outside)], check=True, capture_output=True)  # swapped after it was chosen
        self.addCleanup(lambda: self.folder.is_junction() and self.folder.rmdir())
        self.assertEqual(self.wall(), [])

    def test_a_folder_is_chosen_only_on_this_pc(self):
        (self.folder / "own.jpg").write_bytes(drawn())
        reply = self.send("folder", {"path": str(self.folder)}, REMOTE_ADDR="192.168.77.5")
        self.assertEqual((reply.status_code, household.load(self.owner)["frame"]), (403, {}))

    def test_another_person_gets_none_of_it(self):
        self.send("trips", {"trips": [self.trip.pk]})
        theirs = self.photo(self.other, TravelPlan.objects.create(user=self.other, title="Synthetic coast", destination="Synthetic Coast"))
        self.assertEqual(self.send("trips", {"trips": [theirs.travel_plan_id]}).status_code, 400)
        self.assertEqual(self.status(f"t{theirs.pk}"), 404)
        self.client.force_login(self.other)
        self.assertEqual((self.wall(), self.status(f"t{self.photos[0].pk}"), self.status(f"t{self.photos[0].pk}", "?small=1")), ([], 404, 404))
        self.client.logout()
        self.assertEqual(self.status(f"t{self.photos[0].pk}"), 302)

    def test_odd_requests_change_nothing(self):
        for action, fields in (("trips", {"trips": ["1"]}), ("trips", {"trips": 1}), ("trips", {}), ("hide", {"id": "t1x"}), ("hide", {"id": []}), ("folder", {"path": 5}), ("wipe", {}), ("trips", [])):
            self.assertEqual(self.send(action, fields).status_code, 400, (action, fields))
        self.assertEqual(self.client.post(URL, {"action": "trips", "fields": {"trips": []}, "revision": 99}, content_type="application/json").status_code, 409)
        self.assertEqual(household.load(self.owner)["revision"], 0)
        with patch.object(photo_frame, "MOST_HIDDEN", 0):
            self.send("trips", {"trips": [self.trip.pk]})
            self.assertIn("can be hidden", self.send("hide", {"id": f"t{self.photos[0].pk}"}).json()["detail"])
