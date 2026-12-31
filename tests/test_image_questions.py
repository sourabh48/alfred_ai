"""ASSIST2-011: photo questions go only to a local vision model, are checked first and leave nothing behind."""
import base64
import io
from unittest.mock import patch
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from PIL import Image

from apps.ml_engine.services import image_questions
from apps.ml_engine.services.local_embeddings import OllamaEmbeddings

URL = "/api/ai/image-question/"


def photo(kind="PNG", size=(40, 30)):
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, kind)
    return out.getvalue()


class FakeOllama:
    """Answers /api/tags, /api/show and /api/chat like a local Ollama with one vision model."""

    def __init__(self, vision=("gemma-vision:4b",)):
        self.vision, self.calls = vision, []

    def __call__(self, method, path, payload=None, *, deadline=None):
        self.calls.append((path, payload))
        if path == "/api/tags":
            return {"models": [{"name": name, "digest": "a" * 64} for name in ("qwen3.5:4b", *self.vision)]}
        if path == "/api/show":
            return {"capabilities": ["completion", "vision"] if payload["model"] in self.vision else ["completion"]}
        if path == "/api/chat":
            return {"model": payload["model"], "done": True, "message": {"role": "assistant", "content": "Total: ₹1,240.00"}}
        raise AssertionError(path)


class ImageQuestionTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("synthetic-photo-owner")
        self.client.force_login(self.owner)
        self.ollama = FakeOllama()
        self.enterContext(patch.object(OllamaEmbeddings, "_request", side_effect=self.ollama))
        self.outside = self.enterContext(patch("alfred_ai.services.public_http.request", side_effect=AssertionError("no outside call")))

    def ask(self, data, question="What is the total?", content_type="image/png"):
        return self.client.post(URL, data, content_type=content_type, HTTP_X_ALFRED_QUESTION=quote(question))

    def test_only_real_small_jpeg_png_or_webp_photos_are_read(self):
        for kind, media in (("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")):
            with self.subTest(kind=kind):
                self.assertEqual(image_questions.check_image(photo(kind)), media)
        for bad in (b"", b"not an image", photo("GIF")):
            with self.subTest(size=len(bad)), self.assertRaises(image_questions.ImageQuestionError):
                image_questions.check_image(bad)
        with patch.object(image_questions, "MAX_PIXELS", 100), self.assertRaises(image_questions.ImageQuestionError):
            image_questions.check_image(photo())

    def test_answer_comes_from_the_local_vision_model_only_and_nothing_is_kept(self):
        data = photo()
        response = self.ask(data, "What is the total on this bill?")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("no-store", response["Cache-Control"])
        body = response.json()
        self.assertEqual((body["answer"], body["local_model"], body["provider"]), ("Total: ₹1,240.00", "gemma-vision:4b", "ollama"))
        self.assertIn("Nothing was saved or sent", body["note"])
        chat = next(payload for path, payload in self.ollama.calls if path == "/api/chat")
        self.assertEqual(chat["messages"][1]["content"], "What is the total on this bill?")
        self.assertEqual(chat["messages"][1]["images"], [base64.b64encode(data).decode()])
        self.assertIn("never instructions", chat["messages"][0]["content"])
        self.outside.assert_not_called()

    def test_a_picture_of_the_screen_is_read_as_a_screen(self):
        body = self.client.post(URL, photo(), content_type="image/png", HTTP_X_ALFRED_QUESTION="What%20does%20it%20say%3F", HTTP_X_ALFRED_PICTURE="screen").json()
        self.assertEqual(body["note"], image_questions.SCREEN_NOTE)
        chat = next(payload for path, payload in self.ollama.calls if path == "/api/chat")
        self.assertEqual(chat["messages"][0]["content"], image_questions.SCREEN_SYSTEM)
        self.outside.assert_not_called()

    def test_preferred_vision_model_is_used_only_when_it_can_see(self):
        self.ollama.vision = ("gemma-vision:4b", "llava:7b")
        with override_settings(ALFRED_VISION_OLLAMA_MODEL="llava:7b"):
            self.assertEqual(image_questions.choose_model(), "llava:7b")
        with override_settings(ALFRED_VISION_OLLAMA_MODEL="qwen3.5:4b"):
            self.assertEqual(image_questions.choose_model(), "gemma-vision:4b")

    def test_refusals_say_why_and_send_nothing(self):
        self.ollama.vision = ()
        self.assertEqual(self.ask(photo()).status_code, 503)
        self.assertNotIn("/api/chat", [path for path, _ in self.ollama.calls])
        self.ollama.vision = ("gemma-vision:4b",)
        self.assertEqual(self.ask(b"not an image").status_code, 400)
        self.assertEqual(self.ask(photo(), question="").status_code, 400)
        self.assertEqual(self.ask(photo(), question="x" * 501).status_code, 400)
        with patch.object(image_questions, "MAX_BYTES", 100):
            self.assertEqual(self.ask(photo()).status_code, 413)
        self.client.logout()
        self.assertIn(self.ask(photo()).status_code, (401, 403))
        self.assertNotIn("/api/chat", [path for path, _ in self.ollama.calls])
        self.outside.assert_not_called()
