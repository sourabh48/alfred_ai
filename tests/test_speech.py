"""AI-18: offline speech checks audio before use, stores nothing and runs Piper as a separate program."""
import io
import json
import subprocess
import tempfile
import wave
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import speech


def wav_bytes(seconds=1.0, rate=16000, channels=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"\x01\x00" * int(seconds * rate) * channels)
    return out.getvalue()


class SpeechTests(TestCase):
    def setUp(self):
        self.models = tempfile.TemporaryDirectory()
        self.addCleanup(self.models.cleanup)
        self.settings_override = override_settings(SPEECH_MODEL_DIR=self.models.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.client.force_login(get_user_model().objects.create_user(username="synthetic-speech-owner"))

    def test_audio_is_checked_before_any_model_runs(self):
        self.assertEqual(len(speech.read_wav(wav_bytes(0.5))), 8000)
        for data in (wav_bytes(rate=44100), wav_bytes(channels=2), wav_bytes(0), b"not audio", wav_bytes(31)):
            with self.subTest(size=len(data)), self.assertRaises(speech.SpeechError):
                speech.read_wav(data)

    def test_silence_and_whispers_own_hint_never_become_words(self):
        # 2026-12-13: a silent clip from the wrong microphone came back as "Update Emergency fund saved to 25000.", the hint.
        self.assertEqual(speech._not_the_hint("Update Emergency fund saved to 25000."), "")
        self.assertEqual(speech._not_the_hint("Add a savings goal of 1 lakh by March 2027. Update Emergency fund saved to 25000."), "")
        self.assertEqual(speech._not_the_hint("Update my car fund saved to 5000."), "Update my car fund saved to 5000.")
        with patch.object(speech, "_load_whisper", return_value=(None, None, None)) as load:
            self.assertEqual(speech.transcribe(wav_bytes()), "")  # a near-silent recording never reaches the model
        load.assert_called_once()

    def test_indian_speech_comes_back_in_its_own_script(self):
        # 2026-12-17: whisper-small wrote Piper's Bengali and Kannada in Devanagari; the letters move to their own blocks.
        self.assertEqual(speech._own_script("आपनार भिल", "bn"), "আপনার ভিল")
        self.assertEqual(speech._own_script("बिल।", "kn"), "ಬಿಲ।")  # the danda is shared by every Indian script
        self.assertEqual(speech._own_script("बिल", "hi"), "बिल")
        self.assertEqual(speech._own_script("ऴ", "bn"), "ऴ")  # Bengali has no letter at that place, so it stays
        self.assertEqual(speech._own_script("bill", "ta"), "bill")

    def test_missing_models_are_reported_not_downloaded(self):
        self.assertEqual(speech.status(), {"listen": False, "wake": False, "speak": False, "voices": [], "better_listening": False})
        self.assertEqual(self.client.get("/api/ai/speech/status/").json(), {"listen": False, "wake": False, "speak": False, "voices": [], "better_listening": False})
        self.assertEqual(self.client.post("/api/ai/speech/wake/", wav_bytes(), content_type="audio/wav").status_code, 503)
        response = self.client.post("/api/ai/speech/transcribe/", wav_bytes(), content_type="audio/wav")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.client.post("/api/ai/speech/speak/", {"text": "Hello"}, content_type="application/json").status_code, 503)

    def test_transcribe_reads_recordings_above_the_form_limit_and_rejects_longer_ones(self):
        audio = wav_bytes(20)  # about 640 KB, above the 256 KB form-body limit
        with patch.object(speech, "transcribe", side_effect=lambda data: f"{len(data)} bytes") as run:
            response = self.client.post("/api/ai/speech/transcribe/", audio, content_type="audio/wav")
            self.assertEqual(response.json(), {"text": f"{len(audio)} bytes"})
            too_long = self.client.post("/api/ai/speech/transcribe/", wav_bytes(31), content_type="audio/wav")
        self.assertEqual(too_long.status_code, 413)
        run.assert_called_once()

    def test_speak_runs_piper_as_a_separate_program_and_returns_a_deeper_wav(self):
        voice = Path(self.models.name) / "piper" / speech.VOICE
        voice.parent.mkdir()
        voice.write_bytes(b"synthetic")
        voice.with_suffix(".onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}, "speaker_id_map": {"p254": 76}}))
        done = subprocess.CompletedProcess([], 0, stdout=b"\x00\x01" * 100, stderr=b"")
        with patch.object(speech.importlib.util, "find_spec", return_value=object()), \
                patch.object(speech.subprocess, "run", return_value=done) as run:
            response = self.client.post("/api/ai/speech/speak/", {"text": "  Good   evening.  "}, content_type="application/json")
            blank = self.client.post("/api/ai/speech/speak/", {"text": "   "}, content_type="application/json")
        self.assertEqual((response.status_code, response["Content-Type"], response["Cache-Control"]), (200, "audio/wav", "no-store"))
        with wave.open(io.BytesIO(response.content)) as audio:
            self.assertEqual((audio.getframerate(), audio.getnframes()), (int(22050 * speech.DEEPER), 100))
        command = run.call_args.args[0]
        self.assertEqual(command[1:3], ["-m", "piper"])
        self.assertIn("--output-raw", command)
        self.assertEqual(command[command.index("-s") + 1], "76")
        self.assertEqual(run.call_args.kwargs["input"], b"Good evening.")
        self.assertEqual(blank.status_code, 400)
        run.assert_called_once()

    def test_installed_app_speaks_through_the_standalone_piper_program_only(self):
        """ASSIST2-008: the frozen build cannot run `python -m piper`; it uses piper.exe shipped beside the voice."""
        voice = Path(self.models.name) / "piper" / speech.VOICE
        voice.parent.mkdir()
        voice.write_bytes(b"synthetic")
        voice.with_suffix(".onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}, "speaker_id_map": {"p254": 76}}))
        with patch.object(speech.sys, "frozen", True, create=True), patch.object(speech.importlib.util, "find_spec", return_value=object()):
            self.assertFalse(speech.status()["speak"])  # the pip package is no use inside ALFRED.exe
            program = voice.parent / "piper" / "piper.exe"
            program.parent.mkdir()
            program.write_bytes(b"synthetic")
            self.assertTrue(speech.status()["speak"])
            done = subprocess.CompletedProcess([], 0, stdout=b"\x00\x01" * 10, stderr=b"")
            with patch.object(speech.subprocess, "run", return_value=done) as run:
                speech.speak("Good morning.")
        self.assertEqual(run.call_args.args[0], [str(program), "--model", str(voice), "--speaker", "76", "--output_raw"])
        self.assertEqual(run.call_args.kwargs["input"], b"Good morning.")

    def test_speech_needs_a_signed_in_owner(self):
        self.client.logout()
        for method, url in (("get", "/api/ai/speech/status/"), ("post", "/api/ai/speech/transcribe/"), ("post", "/api/ai/speech/speak/"),
                            ("get", "/api/ai/speech/wake/"), ("post", "/api/ai/speech/wake/")):
            with self.subTest(url=url):
                self.assertIn(getattr(self.client, method)(url).status_code, (401, 403))


class FakeSpotter:
    """Stands in for sherpa-onnx's KeywordSpotter (CI has no wake-word model): hears `keyword` once `at` seconds have arrived."""

    def __init__(self, keyword="", at=0.0):
        self.keyword, self.at, self.fed = keyword, at, []

    def create_stream(self):
        stream = type("Stream", (), {})()
        stream.heard, stream.ready = 0, False
        stream.accept_waveform = lambda rate, samples: (self.fed.append((rate, len(samples))), setattr(stream, "heard", stream.heard + len(samples)),
                                                        setattr(stream, "ready", True))
        return stream

    def is_ready(self, stream):
        return stream.ready

    def decode_stream(self, stream):
        stream.ready = False

    def get_result(self, stream):
        return self.keyword if self.keyword and stream.heard >= self.at * speech.RATE else ""


class WakeWordTests(TestCase):
    """L3-WAKE: "Hey ALFRED" is spotted on this PC, the clip is checked in memory only, and listening pauses for games."""

    def setUp(self):
        self.models = tempfile.TemporaryDirectory()
        self.addCleanup(self.models.cleanup)
        self.settings_override = override_settings(SPEECH_MODEL_DIR=self.models.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.addCleanup(speech._spotter.clear)
        self.client.force_login(get_user_model().objects.create_user(username="synthetic-wake-owner"))

    def install(self, spotter):
        folder = Path(self.models.name) / speech.WAKE_FOLDER
        folder.mkdir()
        for name in speech.WAKE_FILES:
            (folder / name).write_bytes(b"synthetic")
        speech._spotter[:] = [spotter]
        return folder

    def test_hey_alfred_is_spotted_in_memory_without_whisper(self):
        folder = self.install(FakeSpotter("HEY_ALFRED", at=1.2))
        with patch.object(speech.importlib.util, "find_spec", return_value=object()), \
                patch.object(speech, "_load_whisper", side_effect=AssertionError("the spotter alone decides a wake")):
            self.assertTrue(speech.wake_ready())
            self.assertTrue(speech.heard_wake(wav_bytes(3)))
            self.assertFalse(speech.heard_wake(wav_bytes(0.5)))  # a short burst without the phrase
            with self.assertRaises(speech.SpeechError):
                speech.heard_wake(wav_bytes(speech.WAKE_MAX_SECONDS + 1))
        self.assertTrue(all(rate == speech.RATE for rate, _ in speech._spotter[0].fed))
        self.assertEqual(sorted(path.name for path in folder.iterdir()), sorted(speech.WAKE_FILES))  # no sound written to disk
        self.assertEqual(speech.WAKE_KEYWORDS, "\u2581HE Y \u2581A L F RE D @HEY_ALFRED\n")  # "ALFRED" alone never wakes

    def test_the_wake_api_is_owner_only_and_reports_a_full_screen_pause(self):
        self.install(FakeSpotter("HEY_ALFRED", at=0.5))
        with patch.object(speech.importlib.util, "find_spec", return_value=object()), patch.object(speech, "wake_paused", return_value=False):
            self.assertTrue(self.client.get("/api/ai/speech/status/").json()["wake"] is False)  # no Whisper yet: nothing to ask with
            response = self.client.post("/api/ai/speech/wake/", wav_bytes(1.5), content_type="audio/wav")
            self.assertEqual(response.json(), {"wake": True, "paused": False})
            self.assertEqual(self.client.post("/api/ai/speech/wake/", wav_bytes(5), content_type="audio/wav").status_code, 400)
            self.assertEqual(self.client.post("/api/ai/speech/wake/", b"noise", content_type="audio/wav").status_code, 400)
        with patch.object(speech, "wake_paused", return_value=True):
            self.assertEqual(self.client.get("/api/ai/speech/wake/").json(), {"paused": True})

    def test_full_screen_games_pause_listening(self):
        class Shell:
            def __init__(self, state):
                self.state = state

            def SHQueryUserNotificationState(self, pointer):
                pointer._obj.value = self.state
                return 0

        import ctypes

        with patch.object(speech.sys, "platform", "win32"):
            for state, paused in ((1, False), (2, True), (3, True), (4, True), (5, False)):  # 3 = a Direct3D full-screen game
                with self.subTest(state=state), patch.object(ctypes, "windll", type("W", (), {"shell32": Shell(state)})(), create=True):
                    self.assertEqual(speech.wake_paused(), paused)
        with patch.object(speech.sys, "platform", "linux"):
            self.assertFalse(speech.wake_paused())
