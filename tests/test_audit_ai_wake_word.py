"""AI-13, AI-14, AI-15 and AI-23: the wake-word microphone closes on Mute even while the browser is still asking, comes back
after it is unplugged, voice has its own hourly limit, and an ordinary sentence is not taken for "Hey ALFRED"."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

ROOT = Path(__file__).resolve().parents[1]
# A page just big enough for wake_word.js: one fake element kind, a microphone whose permission prompt the test answers.
HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const element = () => ({dataset: {}, style: {}, handlers: {}, hidden: false, isConnected: false, setAttribute() {}, append() {}, remove() {},
    addEventListener(name, run) { this.handlers[name] = run; }});
const made = [], asks = [], saved = {'alfred.wakeWord': 'on'}, pageHandlers = {};
const track = () => ({live: true, handlers: {}, stop() { this.live = false; }, addEventListener(name, run) { this.handlers[name] = run; }});
const microphone = () => { const one = track(); return {one, getTracks: () => [one], getAudioTracks: () => [one]}; };
class AudioContext { constructor() { this.sampleRate = 16000; this.destination = {}; } async close() {} async resume() {}
    createMediaStreamSource() { return {connect() {}}; } createScriptProcessor() { return {connect() {}}; } }
const world = {console, AudioContext, clearInterval() {}, setInterval() {}, getCookie: () => '', location: {assign() {}}, sessionStorage: {setItem() {}},
    CustomEvent: class { constructor(type, more) { this.type = type; Object.assign(this, more); } },
    localStorage: {getItem: key => saved[key] ?? null, setItem: (key, value) => { saved[key] = value; }},
    navigator: {mediaDevices: {getUserMedia: () => new Promise((yes, no) => asks.push({yes, no}))}},
    document: {createElement: () => { const one = element(); made.push(one); return one; }, dispatchEvent() {}, getElementById: () => null,
        addEventListener(name, run) { pageHandlers[name] = run; }, body: {append() {}}},
    fetch: async () => ({ok: true, json: async () => ({paused: false})}),
    AlfredVoiceDevices: {micConstraints: () => ({})}, AlfredVoice: {status: async () => ({wake: true}), stopSpeaking() {}}};
world.window = world;
const source = fs.readFileSync(process.argv[2], 'utf8');
vm.runInNewContext(source, world);
const settle = () => new Promise(done => setTimeout(done, 20));
(async () => {
    const out = {}, pill = made[0], mute = made[2];
    await settle();
    out.asked = asks.length;
    mute.handlers.click();                       // Mute while the browser is still asking for the microphone
    const late = microphone(); asks[0].yes(late); await settle();
    out.muted = [pill.dataset.state, late.one.live];
    mute.handlers.click(); mute.handlers.click(); mute.handlers.click(); await settle();   // unmute, mute, unmute: one prompt, not two
    out.prompts = asks.length;
    const first = microphone(); asks[1].yes(first); await settle();
    out.listening = [pill.dataset.state, first.one.live];
    first.one.live = false; first.one.handlers.ended(); await settle();                    // the microphone is unplugged
    out.unplugged = [pill.dataset.state, asks.length];
    asks[2].no(Object.assign(new Error(), {name: 'NotFoundError'})); await settle();
    asks[3]?.no(Object.assign(new Error(), {name: 'NotFoundError'})); await settle();
    out.none = pill.dataset.state;
    const phrase = vm.runInNewContext(/const PHRASE = (.*);/.exec(source)[1]);
    out.phrases = JSON.parse(process.argv[3]).map(text => phrase.test(text));
    console.log(JSON.stringify(out));
})();
"""
WAKES = ["Hey Alfred, what is due", "Hey, I'll freed.", "Hail Freed", "Pay our free", "Hey, I'll for you", "Pay off read", "Okay Alfred, stop", "Hi, Alfred"]
ORDINARY = ["Okay, so for dinner we have rice", "Hi friend", "Hey friend", "Hello, a fresh start", "Hey Albert", "Hey Alfie", "Hey everyone"]


class WakeWordScriptTests(SimpleTestCase):
    def test_microphone_and_phrase(self):
        with TemporaryDirectory(prefix="alfred-wake-synthetic-") as folder:
            harness = Path(folder) / "wake.cjs"
            harness.write_text(HARNESS, encoding="utf-8")
            result = subprocess.run(["node", str(harness), str(ROOT / "static/js/wake_word.js"), json.dumps(WAKES + ORDINARY)],
                                    capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr[-1500:])
        seen = json.loads(result.stdout)
        self.assertEqual(seen["asked"], 1)
        self.assertEqual(seen["muted"], ["muted", False])
        self.assertEqual(seen["prompts"], 2)
        self.assertEqual(seen["listening"], ["listening", True])
        self.assertEqual(seen["unplugged"], ["unplugged", 3])  # says so, and asks for a microphone again
        self.assertEqual(seen["none"], "unplugged")
        self.assertEqual(seen["phrases"], [True] * len(WAKES) + [False] * len(ORDINARY))


class SpeechBudgetTests(TestCase):
    def test_voice_has_its_own_limit_and_says_when_it_is_reached(self):
        self.enterContext(override_settings(ALFRED_ABUSE_THROTTLE_DIR=self.enterContext(TemporaryDirectory(prefix="alfred-voice-limits-")),
                                            ALFRED_EXPENSIVE_ACCOUNT_LIMIT=1, ALFRED_SPEECH_ACCOUNT_LIMIT=3))
        self.client.force_login(get_user_model().objects.create_user("synthetic-voice", password="synthetic-pass-123"))

        def say():
            return self.client.post("/api/ai/speech/speak/", json.dumps({"text": "Synthetic."}), content_type="application/json")
        with patch("apps.ml_engine.services.speech.speak", return_value=b"RIFF"):
            self.assertNotIn(429, [say().status_code for _ in range(3)])  # not stopped by the budget of 1 for uploads
            refused = say()
        self.assertEqual(refused.status_code, 429)
        self.assertIn("voice limit", refused.json()["detail"])
        self.assertNotEqual(self.client.post("/api/ai/refresh/").status_code, 429)  # voice did not use up the other budget
