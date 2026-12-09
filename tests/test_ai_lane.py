"""AI speed S6: live chat goes first, then alerts and the briefing, then background work; every wait is bounded."""
import threading
import time
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase

from apps.ml_engine.services import ai_lane


class LaneTests(SimpleTestCase):
    def setUp(self):
        cache.delete(ai_lane.KEY)
        ai_lane._last_chat[0] = 0.0
        self.addCleanup(cache.delete, ai_lane.KEY)
        self.enterContext(patch.object(ai_lane, "QUIET_SECONDS", 0.3))

    def run_at(self, level, results, name, deadline=None):
        def work():
            with ai_lane.marked(level), ai_lane.turn(deadline):
                results.append((name, time.monotonic()))
        thread = threading.Thread(target=work)
        thread.start()
        return thread

    def test_background_waits_for_a_running_chat_and_the_quiet_time_after_it(self):
        results, chat_done = [], threading.Event()
        with ai_lane.turn():  # the owner's chat, in this thread
            background = self.run_at(ai_lane.BACKGROUND, results, "background")
            time.sleep(0.3)
            self.assertEqual(results, [])  # still waiting
            ended = time.monotonic()
        background.join(5)
        self.assertEqual(results[0][0], "background")
        self.assertGreaterEqual(results[0][1] - ended, 0.25)  # waited for the quiet time too
        self.assertEqual(ai_lane.busy(), {"chat": 0, "alerts": 0, "background": 0})

    def test_alerts_wait_for_the_chat_but_not_for_the_quiet_time(self):
        results = []
        with ai_lane.turn():
            alert = self.run_at(ai_lane.ALERTS, results, "alert")
            time.sleep(0.2)
            self.assertEqual(results, [])
            ended = time.monotonic()
        alert.join(5)
        self.assertLess(results[0][1] - ended, 0.25)

    def test_a_chat_never_waits_for_background_work(self):
        results, release = [], threading.Event()

        def background():
            with ai_lane.marked(ai_lane.BACKGROUND), ai_lane.turn():
                release.wait(5)
        worker = threading.Thread(target=background)
        worker.start()
        time.sleep(0.05)
        started = time.monotonic()
        with ai_lane.turn():
            results.append(time.monotonic() - started)
        release.set()
        worker.join(5)
        self.assertLess(results[0], 0.1)

    def test_a_chat_in_the_app_process_holds_back_jobs_in_the_worker_process(self):
        cache.set(ai_lane.KEY, {"active": 1, "at": time.time()})  # as the other process publishes it
        results = []
        job = self.run_at(ai_lane.BACKGROUND, results, "job")
        time.sleep(0.3)
        self.assertEqual(results, [])
        cache.set(ai_lane.KEY, {"active": 0, "at": time.time() - 5})
        job.join(5)
        self.assertEqual(len(results), 1)

    def test_waiting_is_bounded_by_the_deadline_and_a_stale_count_is_ignored(self):
        cache.set(ai_lane.KEY, {"active": 1, "at": time.time()})
        started = time.monotonic()
        with ai_lane.marked(ai_lane.BACKGROUND), ai_lane.turn(deadline=time.monotonic() + 5.5):
            waited = time.monotonic() - started
        self.assertLess(waited, 2)  # deadline minus five seconds of margin
        cache.set(ai_lane.KEY, {"active": 3, "at": time.time() - ai_lane.STALE_SECONDS - 1})
        started = time.monotonic()
        with ai_lane.marked(ai_lane.BACKGROUND), ai_lane.turn(deadline=time.monotonic() + 60):
            self.assertLess(time.monotonic() - started, 0.5)

    def test_a_job_call_already_running_is_stopped_for_a_chat_and_tried_again_after_it(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
        seen = []

        class Engine(BaseHTTPRequestHandler):  # one call at a time, like Ollama: the first one runs until dropped
            protocol_version = "HTTP/1.1"  # as Ollama: the connection stays open after the answer

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                seen.append("call")
                if len(seen) == 1:
                    self.rfile.read(1)  # returns when the job's socket is shut
                    seen.append("dropped")
                    return
                body = b'{"done": true}'
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.enterContext(patch("apps.ml_engine.services.local_embeddings.ollama_address", return_value=server.server_address))
        self.enterContext(patch.object(ai_lane, "POLL", 0.05))
        results = []

        def job():
            with ai_lane.marked(ai_lane.BACKGROUND):
                results.append(OllamaEmbeddings()._request("POST", "/api/chat", {"model": "m"}, deadline=time.monotonic() + 30, record=False))
        worker = threading.Thread(target=job)
        worker.start()
        for _ in range(100):
            if seen: break
            time.sleep(0.02)
        cache.set(ai_lane.KEY, {"active": 1, "at": time.time()})  # the owner asks in the app process
        for _ in range(100):
            if "dropped" in seen: break
            time.sleep(0.02)
        self.assertEqual((seen, results), (["call", "dropped"], []))  # the job let go of the model at once
        cache.set(ai_lane.KEY, {"active": 0, "at": time.time() - 5})  # the chat answered
        worker.join(10)
        self.assertEqual((seen, results), (["call", "dropped", "call"], [{"done": True}]))

    def test_a_chat_is_never_stopped_and_a_job_gives_way_a_bounded_number_of_times(self):
        self.assertIsNone(ai_lane.watch(object()))  # a chat's own call is not watched
        tries = []

        def call():
            tries.append(getattr(ai_lane._state, "unwatched", False))
            raise ai_lane.Yielded()
        with ai_lane.marked(ai_lane.BACKGROUND), self.assertRaises(ai_lane.Yielded):
            ai_lane.gives_way(call)
        self.assertEqual(tries, [False] * ai_lane.RETRIES + [True])  # the last try runs unwatched, so a job always finishes

    def test_jobs_are_marked_and_unmarked(self):
        ai_lane.begin_job(ai_lane.BACKGROUND)
        self.assertEqual(ai_lane.level(), ai_lane.BACKGROUND)
        ai_lane.end_job()
        self.assertEqual(ai_lane.level(), ai_lane.CHAT)
        ai_lane.end_job()  # twice is harmless
