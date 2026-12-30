"""DATA-09: a phone deletes everything it keeps, unsent files included, when ALFRED says it was removed. A read that failed,
a damaged list or an older backup must never say that."""
import json
from pathlib import Path
from unittest.mock import patch

from alfred_ai.services import mobile_devices
from tests.test_mobile_devices import PhoneCase


class PhoneListReadTests(PhoneCase):
    def setUp(self):
        super().setUp()
        _, started, secret, _, _ = self.pair()
        self.tokens = self.finish(started, secret)
        self.file = mobile_devices.folder() / "devices.json"
        self.before = self.file.read_bytes()

    def asks(self):
        """Every way a phone reaches its record: a signed-in request and a sign-in."""
        return [self.edge("GET", "/api/m/me/", token=self.tokens["access"]),
                self.edge("POST", "/api/m/token/", {"action": "challenge", "device": self.tokens["device"]})]

    def refuse(self, times):
        real, left = Path.read_text, [times]

        def read(path, *args, **kwargs):
            if path == self.file and left[0]:
                left[0] -= 1
                raise PermissionError(13, "synthetic: another process holds the file")
            return real(path, *args, **kwargs)
        return patch.object(Path, "read_text", read)

    def test_a_list_that_cannot_be_read_never_tells_the_phone_it_was_removed(self):
        with patch("time.sleep"), self.refuse(1000):
            replies = self.asks()
            listed = self.client.get("/api/settings/mobile-devices/")
            paired = self.pc({"action": "pair"})
        for reply in replies:
            self.assertEqual(reply.status_code, 503, reply.content)
            self.assertNotIn("revoked", reply.json())
        self.assertEqual((listed.status_code, paired.status_code), (503, 503))
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self.asks()[0].status_code, 200)

    def test_a_short_refusal_is_waited_out(self):
        with patch("time.sleep"), self.refuse(2):
            self.assertEqual(self.asks()[0].status_code, 200)

    def test_a_damaged_list_is_kept_aside_when_a_phone_is_paired_again(self):
        self.file.write_bytes(b"\x00" * 40)
        for reply in self.asks():
            self.assertEqual(reply.status_code, 503, reply.content)
            self.assertNotIn("revoked", reply.json())
        self.assertEqual(self.file.read_bytes(), b"\x00" * 40)
        _, started, secret, _, _ = self.pair(name="Synthetic second")
        self.finish(started, secret)
        kept, = self.file.parent.glob("devices.json.damaged-*")
        self.assertEqual(kept.read_bytes(), b"\x00" * 40)
        self.assertEqual([d["name"] for d in mobile_devices.devices(self.owner)], ["Synthetic second"])

    def test_a_phone_missing_from_a_restored_list_is_asked_to_pair_again_not_to_wipe(self):
        mobile_devices._save({"devices": {}})
        for reply in self.asks():
            self.assertEqual(reply.status_code, 401, reply.content)
            self.assertNotIn("revoked", json.loads(reply.content))
