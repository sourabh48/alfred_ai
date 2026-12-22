"""ASSIST2-008: the installed app downloads the offline voices and a small Piper runtime, each pinned by size and hash."""
import hashlib
import io
import json
import tarfile
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import speech, speech_models


def archive(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as out:
        for name, body in files.items():
            out.writestr(name, body)
    return data.getvalue()


class Served:
    """A stand-in for urlopen that serves fixed bytes per URL and counts requests."""
    def __init__(self, files):
        self.files, self.asked = files, []

    def __call__(self, url, timeout=None):
        self.asked.append(url)
        body = self.files[url]
        response = io.BytesIO(body)
        response.__enter__, response.__exit__ = lambda: response, lambda *a: False
        return response


def pinned(files):
    return [(url, url.rsplit("/", 1)[-1], len(body), hashlib.sha256(body).hexdigest()) for url, body in files.items()]


class SpeechModelTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(SPEECH_MODEL_DIR=str(self.root)))
        self.files = {"https://example.invalid/python-3.12.10-embed-amd64.zip": archive({"python.exe": b"synthetic"}),
                      "https://example.invalid/piper_tts-1.8.0-cp39-abi3-win_amd64.whl": archive({"piper/__init__.py": b""})}

    def test_runtime_is_built_from_checked_files_and_kept_on_the_next_run(self):
        served = Served(self.files)
        with patch.object(speech_models, "RUNTIME", pinned(self.files)):
            self.assertEqual(speech_models.install_runtime(self.root, served), "installed the Piper runtime")
            self.assertEqual(speech_models.install_runtime(self.root, served), "kept the Piper runtime")
        runtime = self.root / "piper" / "runtime"
        self.assertTrue((runtime / "Lib" / "site-packages" / "piper" / "__init__.py").is_file())
        self.assertEqual((runtime / "python312._pth").read_text(encoding="utf-8"), "python312.zip\n.\nLib\\site-packages\n")
        self.assertEqual(len(served.asked), 2)  # nothing fetched again once it is here
        self.assertFalse((self.root / "piper" / "runtime.part").exists())

    def test_a_changed_or_escaping_file_keeps_nothing(self):
        bad = dict(self.files)
        rows = pinned(self.files)
        bad["https://example.invalid/piper_tts-1.8.0-cp39-abi3-win_amd64.whl"] = archive({"piper/__init__.py": b"changed"})
        with patch.object(speech_models, "RUNTIME", rows), self.assertRaisesRegex(ValueError, "hash mismatch"):
            speech_models.install_runtime(self.root, Served(bad))
        escaping = {"https://example.invalid/python-3.12.10-embed-amd64.zip": archive({"../outside.exe": b"synthetic"})}
        with patch.object(speech_models, "RUNTIME", pinned(escaping)), self.assertRaisesRegex(ValueError, "leaves its folder"):
            speech_models.install_runtime(self.root, Served(escaping))
        self.assertFalse((self.root / "piper" / "runtime").exists())
        self.assertFalse((self.root / "piper" / "outside.exe").exists())
        self.assertFalse((self.root / "piper" / "runtime.part").exists())

    def test_installed_app_speaks_through_the_downloaded_runtime_first(self):
        voice = self.root / "piper" / speech.VOICE
        (self.root / "piper" / "runtime").mkdir(parents=True)
        program = self.root / "piper" / "runtime" / "python.exe"
        program.write_bytes(b"synthetic")
        (self.root / "piper" / "piper").mkdir()
        (self.root / "piper" / "piper" / "piper.exe").write_bytes(b"synthetic")  # refuses eight of the ten voices
        with patch.object(speech.sys, "frozen", True, create=True):
            self.assertEqual(speech._piper_command(voice, "76"),
                             [str(program), "-m", "piper", "-m", str(voice), "-s", "76", "--output-raw"])

    def test_only_the_manager_starts_the_download_and_everyone_sees_the_status(self):
        users = get_user_model().objects
        manager, other = users.create_user(username="synthetic-voice-manager"), users.create_user(username="synthetic-voice-other")
        url = "/api/settings/speech-models/"
        self.client.force_login(other)
        self.assertEqual(self.client.post(url, json.dumps({"action": "download"}), content_type="application/json").status_code, 403)
        shown = self.client.get(url).json()
        self.assertEqual((shown["listen"], shown["speak"], shown["can_manage"]), (False, False, False))
        self.client.force_login(manager)
        with patch.object(speech_models, "start") as start:
            self.assertEqual(self.client.post(url, json.dumps({"action": "nope"}), content_type="application/json").status_code, 400)
            response = self.client.post(url, json.dumps({"action": "download"}), content_type="application/json")
            self.client.post(url, json.dumps({"action": "better_listening"}), content_type="application/json")
            self.client.post(url, json.dumps({"action": "wake_word"}), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([(c.kwargs.get("better"), c.kwargs.get("wake")) for c in start.call_args_list], [(False, False), (True, False), (False, True)])
        self.assertEqual(start.call_args.args, (str(self.root),))
        self.assertEqual(response["Cache-Control"], "no-store, private")
        self.client.logout()
        self.assertIn(self.client.get(url).status_code, (302, 401, 403))


    def test_better_listening_downloads_only_the_pinned_larger_whisper_and_indian_speech_uses_it(self):
        body = b"synthetic whisper"
        source = ("example/whisper", "rev", "whisper-large-v3-turbo")
        row = (source, "model.safetensors", len(body), hashlib.sha256(body).hexdigest())
        served = Served({"https://huggingface.co/example/whisper/resolve/rev/model.safetensors": body})
        with patch.object(speech_models, "BETTER", [row]), patch.object(speech_models, "FILES", []) as _:
            self.assertEqual(speech_models.download_all(self.root, opener=served, better=True), ["downloaded model.safetensors"])
        self.assertEqual(len(served.asked), 1)  # no voices, no Piper runtime
        self.assertEqual(speech._whisper_folder("ml"), "whisper-large-v3-turbo")
        self.assertEqual(speech._whisper_folder("en"), "whisper-base")  # English keeps the small model and its money hint
        self.assertTrue(speech.status()["better_listening"])
        self.assertTrue(all(len(r[3]) in (40, 64) and r[2] > 0 for r in speech_models.BETTER))

    def test_wake_model_comes_from_one_pinned_archive_and_keeps_only_its_checked_files(self):
        # L3-WAKE: the official sherpa-onnx release archive, checked as a whole, then each kept file by size and hash.
        files = {name: f"synthetic {name}".encode() for name in speech_models.WAKE_FILES}
        def tarball(members):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w:bz2") as out:
                for name, body in members.items():
                    info = tarfile.TarInfo(name); info.size = len(body); out.addfile(info, io.BytesIO(body))
            return data.getvalue()
        good = tarball({**{f"model/{name}": body for name, body in files.items()}, "model/../../escape.onnx": b"x", "model/test_wavs/0.wav": b"x"})
        pins = {name: (len(body), hashlib.sha256(body).hexdigest()) for name, body in files.items()}
        url = "https://example.invalid/kws.tar.bz2"
        served = Served({url: good})
        with patch.object(speech_models, "WAKE", (url, len(good), hashlib.sha256(good).hexdigest())), patch.object(speech_models, "WAKE_FILES", pins):
            self.assertEqual(speech_models.download_all(self.root, opener=served, wake=True), ["installed the wake-word model"])
            self.assertEqual(speech_models.install_wake(self.root, served), "kept the wake-word model")
            self.assertEqual(len(served.asked), 1)
            self.assertEqual(sorted(p.name for p in (self.root / "wake-word").iterdir()), sorted(files))
            self.assertFalse(list(self.root.rglob("escape.onnx")) + list(self.root.rglob("*.wav")))
            (self.root / "wake-word" / "tokens.txt").write_bytes(b"changed")
            changed = tarball({f"model/{name}": b"changed" for name in files})
            with patch.object(speech_models, "WAKE", (url, len(changed), hashlib.sha256(changed).hexdigest())), \
                    self.assertRaisesRegex(ValueError, "hash mismatch"):
                speech_models.install_wake(self.root, Served({url: changed}))
        self.assertEqual((self.root / "wake-word" / "tokens.txt").read_bytes(), b"changed")  # nothing replaced by a bad archive
        self.assertEqual({name: len(pin[1]) for name, pin in speech_models.WAKE_FILES.items()},
                         {name: 64 for name in speech_models.WAKE_FILES})
        self.assertTrue(set(speech.WAKE_FILES) <= set(speech_models.WAKE_FILES))  # everything the spotter loads is downloaded
