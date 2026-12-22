"""Offline speech for the assistant (AI-18).

Speech-to-text runs Whisper base in process through the installed transformers.
Text-to-speech runs Piper as a separate program: Piper is GPL-3.0, so ALFRED
never imports it. Audio is processed in memory and never stored.
"""
from __future__ import annotations

import importlib.util
import io
import json
import re
import os
import subprocess
import sys
import threading
import unicodedata
import wave
from pathlib import Path

import numpy as np
from django.conf import settings

RATE = 16000
MAX_SECONDS = 30
MAX_AUDIO_BYTES = 44 + RATE * 2 * MAX_SECONDS
MAX_SPEAK_CHARS = 600
VOICE = "en_GB-vctk-medium.onnx"
SPEAKER = "p254"  # VCTK Southern English male; the deepest of the British male voices checked
DEEPER = 0.96  # play slightly slower and lower than the stock voice for a calm, measured tone

# APP2-014: Whisper hears all of these; each has one official Piper voice except Punjabi, which has none yet.
LANGUAGES = {"en": "English", "hi": "Hindi", "bn": "Bengali", "mr": "Marathi", "ta": "Tamil", "te": "Telugu", "kn": "Kannada",
             "ml": "Malayalam", "gu": "Gujarati", "pa": "Punjabi", "ur": "Urdu"}
VOICES = {"en": (VOICE, SPEAKER), "hi": ("hi_IN-rohan-medium.onnx", None), "bn": ("bn_BD-google-medium.onnx", None),
          "mr": ("mr_IN-google-medium.onnx", None), "ta": ("ta_IN-google-medium.onnx", None), "te": ("te_IN-venkatesh-medium.onnx", None),
          "kn": ("kn_IN-google-medium.onnx", None), "ml": ("ml_IN-arjun-medium.onnx", None), "gu": ("gu_IN-google-medium.onnx", None),
          "ur": ("ur_PK-fasih-medium.onnx", None)}
# Steers Whisper toward money words: without it, "1 lakh by March" came back as "1-Lac by much".
SILENT_RMS = 0.001  # a silent or wrong microphone measured 0.0002-0.0009; the faintest real speech 0.0019 (2026-12-13)
SCRIPT_BLOCK = {"bn": 0x0980, "pa": 0x0A00, "gu": 0x0A80, "te": 0x0C00, "kn": 0x0C80, "ml": 0x0D00}  # see _own_script
FALLBACK = (0.0, 0.2, 0.4, 0.6)
HINT = "Add a savings goal of 1 lakh by March 2027. Update Emergency fund saved to 25000."
_lock = threading.Lock()
_whisper = {}
# L3-WAKE "Hey ALFRED" (sherpa-onnx keyword spotting, Apache-2.0; owner decision 7, 2026-11-27). The keyword is the
# GigaSpeech model's own BPE pieces for "HEY ALFRED", so nothing is trained. A bare "ALFRED" is not a keyword: on
# 2026-12-18 it fired about three times a minute on ordinary synthetic speech ("Alfie", "All first", "Add two cups").
# The spotter only opens the microphone to a question; the question's own transcript must still start with the phrase
# (static/js/wake_word.js), so a wrong wake asks nothing.
WAKE_FOLDER = "wake-word"
WAKE_FILES = ("tokens.txt", "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
              "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx", "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
WAKE_KEYWORDS = "\u2581HE Y \u2581A L F RE D @HEY_ALFRED\n"
WAKE_MAX_SECONDS = 4
_wake_lock = threading.Lock()
_spotter = []


class SpeechError(ValueError):
    pass


class SpeechUnavailable(RuntimeError):
    pass


def _root() -> Path:
    return Path(settings.SPEECH_MODEL_DIR)


def _piper_command(voice: Path, speaker: str) -> list[str] | None:
    """Piper stays a separate program: the downloaded Piper runtime (ASSIST2-008: the installed app cannot run
    `python -m`), else a standalone piper.exe, else the pip package from a checkout. ALFRED.exe never contains Piper."""
    runtime = _root() / "piper" / "runtime" / "python.exe"
    if runtime.is_file():
        return [str(runtime), "-m", "piper", "-m", str(voice), "-s", speaker, "--output-raw"]
    program = _root() / "piper" / "piper" / "piper.exe"
    if program.is_file():
        return [str(program), "--model", str(voice), "--speaker", speaker, "--output_raw"]
    if not getattr(sys, "frozen", False) and importlib.util.find_spec("piper") is not None:
        return [sys.executable, "-m", "piper", "-m", str(voice), "-s", speaker, "--output-raw"]
    return None


def _voice_ready(language: str) -> bool:
    voice = _root() / "piper" / VOICES[language][0] if language in VOICES else None
    return bool(voice) and _piper_command(voice, "0") is not None and voice.is_file() and voice.with_suffix(".onnx.json").is_file()


def _whisper_folder(language: str) -> str:
    """English keeps Whisper base with the money hint; other languages use the best multilingual Whisper installed: the
    optional large-v3-turbo ("better listening"), then whisper-small."""
    if language != "en":
        for folder in ("whisper-large-v3-turbo", "whisper-small"):
            if (_root() / folder / "model.safetensors").is_file():
                return folder
    return "whisper-base"


def wake_ready() -> bool:
    folder = _root() / WAKE_FOLDER
    return all((folder / name).is_file() for name in WAKE_FILES) and importlib.util.find_spec("sherpa_onnx") is not None


def status() -> dict:
    listen = (_root() / "whisper-base" / "model.safetensors").is_file()
    return {
        "listen": listen,
        "wake": listen and wake_ready(),
        "speak": _voice_ready("en"),
        "voices": [code for code in VOICES if code != "en" and _voice_ready(code)],  # APP2-014
        "better_listening": (_root() / "whisper-large-v3-turbo" / "model.safetensors").is_file(),
    }


def read_wav(data: bytes) -> np.ndarray:
    if len(data) > MAX_AUDIO_BYTES:
        raise SpeechError(f"Recordings are limited to {MAX_SECONDS} seconds.")
    try:
        with wave.open(io.BytesIO(data)) as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, RATE):
                raise SpeechError("Send 16 kHz mono 16-bit audio.")
            frames = audio.readframes(audio.getnframes())
    except (wave.Error, EOFError) as error:
        raise SpeechError("The recording is not valid WAV audio.") from error
    if not frames:
        raise SpeechError("No audio was recorded.")
    return np.frombuffer(frames, "<i2").astype(np.float32) / 32768.0


def _load_whisper(folder: str = "whisper-base"):
    if folder not in _whisper:
        path = _root() / folder
        if not (path / "model.safetensors").is_file():
            raise SpeechUnavailable("The offline speech-to-text model is not installed.")
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        processor = WhisperProcessor.from_pretrained(path, local_files_only=True)
        # large-v3-turbo ships half-precision weights; the processor gives float32 features, so load every model in float32
        model = WhisperForConditionalGeneration.from_pretrained(path, local_files_only=True, use_safetensors=True, torch_dtype="float32")
        _whisper[folder] = (processor, model.eval(), processor.get_prompt_ids(HINT, return_tensors="pt"))
    return _whisper[folder]


def transcribe(data: bytes, language: str = "en") -> str:
    if language not in LANGUAGES:
        raise SpeechError("Choose one of the listed languages.")
    audio = read_wav(data)
    import torch

    with _lock:
        processor, model, hint = _load_whisper(_whisper_folder(language))
        if float(np.sqrt(np.mean(audio * audio))) < SILENT_RMS:
            return ""  # a silent or wrong microphone: Whisper would only invent words
        features = processor(audio, sampling_rate=RATE, return_tensors="pt").input_features
        with torch.inference_mode():
            if language == "en":
                tokens = model.generate(features, language=language, task="transcribe", prompt_ids=hint)
            else:  # whisper-small looped on a Kannada clip; retrying warmer when the text repeats itself ended that (2026-12-17)
                tokens = model.generate(features, language=language, task="transcribe", do_sample=False, temperature=FALLBACK,
                                        compression_ratio_threshold=1.8, logprob_threshold=-1.0)
    return _own_script(_not_the_hint(processor.batch_decode(tokens, skip_special_tokens=True)[0].strip()), language)


def _load_spotter():
    if not _spotter:
        import sherpa_onnx

        folder = _root() / WAKE_FOLDER
        keywords = folder / "alfred_keywords.txt"
        if not keywords.is_file() or keywords.read_text(encoding="utf-8") != WAKE_KEYWORDS:
            keywords.write_text(WAKE_KEYWORDS, encoding="utf-8")
        tokens, encoder, decoder, joiner = (str(folder / name) for name in WAKE_FILES)
        # Measured 2026-12-18 on synthetic voices: 8 search paths and a 5.0 boost hear far more than the defaults (4, 1.0).
        _spotter.append(sherpa_onnx.KeywordSpotter(tokens=tokens, encoder=encoder, decoder=decoder, joiner=joiner,
                                                   keywords_file=str(keywords), num_threads=1, max_active_paths=8,
                                                   keywords_score=5.0, keywords_threshold=0.02))
    return _spotter[0]


def heard_wake(data: bytes) -> bool:
    """Whether a short clip holds "Hey ALFRED". Runs on this PC's processor; the clip is only held in memory."""
    audio = read_wav(data)
    if len(audio) > RATE * WAKE_MAX_SECONDS:
        raise SpeechError(f"Wake checks take at most {WAKE_MAX_SECONDS} seconds of sound.")
    if not wake_ready():
        raise SpeechUnavailable("The offline wake-word model is not installed.")
    with _wake_lock:
        spotter = _load_spotter()
        stream = spotter.create_stream()
        stream.accept_waveform(RATE, np.concatenate([audio, np.zeros(RATE // 2, np.float32)]))  # quiet lets the last word end
        while spotter.is_ready(stream):
            spotter.decode_stream(stream)
            if spotter.get_result(stream):
                return True
    return False


def wake_paused() -> bool:
    """True while a full-screen game, video or presentation has the screen (Windows' own "do not disturb" state)."""
    if sys.platform != "win32":
        return False
    import ctypes

    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
    except (AttributeError, OSError):
        return False
    return state.value in (2, 3, 4)  # QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE


def _own_script(text: str, language: str) -> str:
    """whisper-small writes Bengali, Gujarati, Telugu, Kannada, Malayalam and Punjabi speech in Devanagari (Hindi) letters
    (2026-12-17: 0% match for those, right sounds). Their Unicode blocks follow Devanagari's layout, so each letter moves
    to the same place in the language's own block; a place that block leaves empty keeps the Devanagari letter."""
    base = SCRIPT_BLOCK.get(language)
    if base is None:
        return text
    out = []
    for c in text:
        moved = chr(base + ord(c) - 0x0900) if 0x0900 <= ord(c) <= 0x097F and c not in "\u0964\u0965" else c
        out.append(moved if unicodedata.name(moved, "") else c)
    return "".join(out)


def _not_the_hint(text: str) -> str:
    """Whisper repeats its prompt on silence or a dead microphone ('Update Emergency fund saved to 25000.' from a silent
    clip, 2026-12-13): a sentence of the hint is never the person's words, so it is dropped."""
    hint = {" ".join(s.lower().split()) for s in re.split(r"(?<=[.!?])\s+", HINT)}
    kept = [s for s in re.split(r"(?<=[.!?])\s+", text) if " ".join(s.lower().split()) not in hint]
    return " ".join(kept).strip()


def speak(text, language: str = "en") -> bytes:
    text = " ".join(str(text or "").split())[:MAX_SPEAK_CHARS]
    if not text:
        raise SpeechError("There is nothing to read aloud.")
    if not _voice_ready(language):
        raise SpeechUnavailable(f"The offline {LANGUAGES.get(language, 'English')} voice is not installed.")
    name, speaker = VOICES[language]
    voice = _root() / "piper" / name
    config = json.loads(voice.with_suffix(".onnx.json").read_text(encoding="utf-8"))
    speakers = config.get("speaker_id_map") or {}
    command = _piper_command(voice, str(speakers[speaker] if speaker else min(speakers.values(), default=0)))
    try:
        result = subprocess.run(
            command, input=text.encode("utf-8"), capture_output=True, timeout=60, check=True,
            env={**os.environ, "PYTHONUTF8": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SpeechUnavailable("The offline voice could not run.") from error
    if not result.stdout:
        raise SpeechUnavailable("The offline voice produced no audio.")
    out = io.BytesIO()
    with wave.open(out, "wb") as target:  # raw 16-bit mono PCM, played back slightly slower and lower
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(int(config["audio"]["sample_rate"] * DEEPER))
        target.writeframes(result.stdout)
    return out.getvalue()
