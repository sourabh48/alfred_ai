"""AI speed S5: ALFRED Decide answers several pick-one questions in one call, never outside the allowed answers."""
import json
import math

from django.test import SimpleTestCase

from apps.ml_engine.services.decide import decide
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable

QUESTIONS = [{"id": "category", "question": "Which category is this?", "choices": ["food", "travel", "bills"]},
             {"id": "kind", "question": "Is it a bill or a receipt?", "choices": ["bill", "receipt"]}]


class Client:
    model = "synthetic-quick:1b"

    def __init__(self, *replies):
        self.replies, self.bodies = list(replies), []

    def _request(self, method, path, body, *, deadline=None):
        self.bodies.append(body)
        content, logprobs = self.replies.pop(0)
        result = {"model": self.model, "done": True, "message": {"role": "assistant", "content": content}}
        return result | ({"logprobs": logprobs} if logprobs is not None else {})


def tokens(content, sure):
    """Split the reply into tokens; the answer tokens get the given log-probabilities."""
    parts = ['{"category":"', "fo", "od", '","kind":"', "bill", '"}']
    assert "".join(parts) == content
    return [{"token": part, "logprob": sure.get(part, 0.0)} for part in parts]


class DecideTests(SimpleTestCase):
    def test_one_call_answers_every_question_with_an_enum_per_question_and_token_confidence(self):
        content = '{"category":"food","kind":"bill"}'
        client = Client((content, tokens(content, {"fo": math.log(0.9), "od": math.log(0.9), "bill": math.log(0.6)})))
        result = decide("Synthetic: Pizza Corner, 2 pizzas", QUESTIONS, client=client, deadline=10**12)
        self.assertEqual(result, {"category": {"answer": "food", "confidence": 0.81, "review": False},
                                  "kind": {"answer": "bill", "confidence": 0.6, "review": True}})
        body, = client.bodies  # one call
        self.assertEqual(body["format"]["properties"]["category"]["enum"], ["food", "travel", "bills"])
        self.assertEqual(body["format"]["required"], ["category", "kind"])
        self.assertTrue(body["logprobs"])
        self.assertFalse(body["think"])
        sent = json.loads(body["messages"][1]["content"])
        self.assertEqual(list(sent), ["questions", "text"])  # the fixed questions come first

    def test_without_log_probabilities_a_second_reversed_ask_measures_agreement(self):
        client = Client(('{"category":"food","kind":"bill"}', None), ('{"category":"food","kind":"receipt"}', None))
        result = decide("Synthetic text", QUESTIONS, client=client, deadline=10**12)
        self.assertEqual((result["category"]["confidence"], result["category"]["review"]), (0.8, False))
        self.assertEqual((result["kind"]["confidence"], result["kind"]["review"]), (0.4, True))
        self.assertEqual(client.bodies[1]["format"]["properties"]["kind"]["enum"], ["receipt", "bill"])

    def test_an_answer_outside_the_list_or_a_broken_reply_is_refused(self):
        for reply in ('{"category":"shoes","kind":"bill"}', '{"category":"food"}', "not json"):
            with self.subTest(reply=reply), self.assertRaises(EmbeddingUnavailable):
                decide("Synthetic text", QUESTIONS, client=Client((reply, None)), deadline=10**12)

    def test_bad_questions_are_refused_before_any_call(self):
        client = Client()
        for questions in ([], [{"id": "Bad Id", "question": "q", "choices": ["a", "b"]}],
                          [{"id": "a", "question": "q", "choices": ["only"]}], [{"id": "a", "question": "q", "choices": ["x", "x"]}],
                          QUESTIONS + [QUESTIONS[0]], "category"):
            with self.subTest(questions=questions), self.assertRaises(ValueError):
                decide("text", questions, client=client, deadline=10**12)
        with self.assertRaises(ValueError):
            decide("  ", QUESTIONS, client=client, deadline=10**12)
        self.assertEqual(client.bodies, [])

    def test_tokens_that_do_not_line_up_with_the_reply_fall_back_to_agreement(self):
        content = '{"category":"food","kind":"bill"}'
        client = Client((content, [{"token": "garbage", "logprob": -0.1}]), (content, None))
        result = decide("Synthetic text", QUESTIONS, client=client, deadline=10**12)
        self.assertEqual(result["category"]["confidence"], 0.8)
        self.assertEqual(len(client.bodies), 2)
