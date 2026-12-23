"""APP2-002 and APP2-014: hold to talk on the phone. This PC's Whisper hears the recording, Ask ALFRED answers, this PC's
Piper reads the answer back; Hindi (and other Indian languages) are heard and answered in the same language, translated on
this PC with the English original beside it. Stand-in Whisper, Piper and model; nothing is stored or sent elsewhere."""
import base64
import json
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import override_settings

from alfred_ai.services import mobile_chat
from apps.ml_engine.services import speech
from tests.test_mobile_chat import ANSWER
from tests.test_mobile_devices import PhoneCase, SECRET
from tests.test_persistent_memory import SyntheticEmbeddings
from tests.test_speech import wav_bytes

HINDI_ANSWER = "इस महीने आपने ₹12,400 खर्च किए।"


class PhoneVoiceTests(PhoneCase):
    def setUp(self):
        super().setUp()
        from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "vault"), ALFRED_ABUSE_THROTTLE_DIR=str(self.root / "limits"),
                                            MEDIA_ROOT=self.root / "media"))
        self.enterContext(_offline_fixture_patches())
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.model = self.enterContext(patch("apps.ml_engine.api.views.hybrid_answer",
                                             return_value={**ANSWER, "answer": "You spent ₹12,400 this month."}))
        self.heard = self.enterContext(patch.object(speech, "transcribe", return_value="How much did I spend this month?"))
        self.spoken = self.enterContext(patch.object(speech, "speak", return_value=b"RIFF-synthetic-reply"))
        _, started, secret, _, _ = self.pair()
        self.access = self.finish(started, secret)["access"]

    def talk(self, language="en", audio=None):
        return self.client.post(f"/api/m/chat/voice/?language={language}", audio or wav_bytes(1.5), content_type="audio/wav",
                                HTTP_X_ALFRED_EDGE="funnel", HTTP_X_ALFRED_EDGE_SECRET=SECRET, HTTP_X_ALFRED_CLIENT_IP="8.8.4.4",
                                HTTP_AUTHORIZATION=f"Bearer {self.access}")

    def test_a_spoken_question_is_heard_answered_and_read_back_by_this_pc(self):
        reply = self.talk()
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual(reply["Cache-Control"], "no-store")
        data = reply.json()
        self.assertEqual((data["heard"], data["answer"]), ("How much did I spend this month?", "You spent ₹12,400 this month."))
        self.assertEqual(base64.b64decode(data["audio"]), b"RIFF-synthetic-reply")
        self.assertEqual(self.heard.call_args.args[1], "en")
        self.assertEqual(self.heard.call_args.args[0][:4], b"RIFF")  # the recording itself, read past the 256 KB form limit
        self.assertEqual(self.spoken.call_args.args, ("You spent ₹12,400 this month.", "en"))
        self.assertEqual(self.model.call_args.args[2], "How much did I spend this month?")  # the PC's own Ask ALFRED
        self.assertNotIn("original", data)
        device, = self.client.get("/api/settings/mobile-devices/").json()["devices"]
        self.assertIn("voice", [item["action"] for item in device["audit"]])
        self.assertEqual(self.talk(language="xx").status_code, 400)
        self.spoken.side_effect = speech.SpeechUnavailable("no voice")
        self.assertIn("shown, not read aloud", self.talk().json()["voice_note"])
        self.heard.side_effect = speech.SpeechUnavailable("The offline speech-to-text model is not installed.")
        self.assertEqual(self.talk().status_code, 503)

    def test_hindi_is_heard_and_answered_in_hindi_with_the_english_original_beside_it(self):
        self.heard.return_value = "इस महीने मैंने कितना खर्च किया?"
        self.enterContext(patch("alfred_ai.services.mobile_chat.question_in_english", return_value="How much did I spend this month?"))
        with patch("apps.ml_engine.services.local_translation.translate",
                   return_value={"translation": HINDI_ANSWER, "withheld": False}) as translate:
            data = self.talk(language="hi").json()
        self.assertEqual(self.model.call_args.args[2], "How much did I spend this month?")  # looked up in English
        self.assertEqual((data["heard"], data["answer"], data["original"]), ("इस महीने मैंने कितना खर्च किया?", HINDI_ANSWER,
                                                                             "You spent ₹12,400 this month."))
        self.assertEqual(translate.call_args.args, ("You spent ₹12,400 this month.", "Hindi"))
        self.assertEqual(self.heard.call_args.args[1], "hi")
        self.assertEqual(self.spoken.call_args.args, (HINDI_ANSWER, "hi"))
        with patch("apps.ml_engine.services.local_translation.translate", return_value={"translation": None, "withheld": True}):
            kept = self.edge("POST", "/api/m/chat/", {"query": "इस महीने मैंने कितना खर्च किया?"}, token=self.access).json()
        self.assertEqual(kept["answer"], "You spent ₹12,400 this month.")  # a translation that changed a number is not shown
        self.assertIn("could not put this answer into Hindi", kept["language_note"])

    def test_a_typed_question_is_answered_in_the_language_of_its_script(self):
        self.assertEqual(mobile_chat.written_in("इस महीने मेरा EMI कितना है?"), "Hindi")
        self.assertEqual(mobile_chat.written_in("எனது செலவு எவ்வளவு?"), "Tamil")
        self.assertIsNone(mobile_chat.written_in("How much did I spend?"))
        self.enterContext(patch("alfred_ai.services.mobile_chat.question_in_english", return_value="How much did I spend this month?"))
        with patch("apps.ml_engine.services.local_translation.translate",
                   return_value={"translation": HINDI_ANSWER, "withheld": False}):
            data = self.edge("POST", "/api/m/chat/", {"query": "इस महीने मैंने कितना खर्च किया?"}, token=self.access).json()
        self.assertEqual((data["answer"], data["original"]), (HINDI_ANSWER, "You spent ₹12,400 this month."))

    def test_the_phone_shows_talk_only_when_this_pc_can_hear(self):
        home = self.edge("GET", "/api/m/home/", token=self.access).json()
        self.assertIs(home["listen"], False)  # no Whisper in the test models folder


class SpeechLanguageTests(PhoneCase):
    def test_each_language_uses_its_own_piper_voice_and_whisper_is_told_the_language(self):
        models = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(SPEECH_MODEL_DIR=str(models)))
        name = speech.VOICES["hi"][0]
        voice = models / "piper" / name
        voice.parent.mkdir()
        voice.write_bytes(b"synthetic")
        voice.with_suffix(".onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}, "speaker_id_map": {}}))
        with patch.object(speech.importlib.util, "find_spec", return_value=object()):
            self.assertEqual(speech.status(), {"listen": False, "wake": False, "speak": False, "voices": ["hi"], "better_listening": False})
            done = subprocess.CompletedProcess([], 0, stdout=b"\x00\x01" * 10, stderr=b"")
            with patch.object(speech.subprocess, "run", return_value=done) as run:
                speech.speak(HINDI_ANSWER, "hi")
            with self.assertRaisesRegex(speech.SpeechUnavailable, "Tamil voice is not installed"):
                speech.speak("வணக்கம்", "ta")
        command = run.call_args.args[0]
        self.assertEqual((command[command.index("-m", 2) + 1], command[command.index("-s") + 1]), (str(voice), "0"))
        self.assertEqual(run.call_args.kwargs["input"], HINDI_ANSWER.encode())
        with self.assertRaises(speech.SpeechError):
            speech.transcribe(wav_bytes(), "xx")
        self.assertEqual(speech._whisper_folder("hi"), "whisper-base")  # the larger model only once it is installed
        (models / "whisper-small").mkdir()
        (models / "whisper-small" / "model.safetensors").write_bytes(b"synthetic")
        self.assertEqual((speech._whisper_folder("hi"), speech._whisper_folder("en")), ("whisper-small", "whisper-base"))
