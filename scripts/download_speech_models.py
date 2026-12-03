"""One-time, owner-approved download of the offline speech models (AI-18).

Files are pinned to a Hugging Face revision and checked by size and hash before
they are kept. After this runs, speech works offline; nothing here runs at startup.
"""
from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = Path(os.environ.get("ALFRED_SPEECH_MODEL_DIR") or ROOT / "ml_models" / "speech")

WHISPER = ("openai/whisper-base", "e37978b90ca9030d5170a5c07aadb050351a65bb", "whisper-base")
PIPER = ("rhasspy/piper-voices", "e7229f7d33a10e145e109b886d661984201ac3c4", "piper")
# APP2-014 (downloads owner-approved 2026-12-03, official sources only): the larger multilingual Whisper and one Piper
# voice for each Indian language Piper covers.
WHISPER_SMALL = ("openai/whisper-small", "973afd24965f72e36ca33b3055d56a652f456b4d", "whisper-small")
PIPER_IN = ("rhasspy/piper-voices", "670c4b326e8dfbdbbe6c14a9c5f56d4bb93dcd05", "piper")
# (source, path in repository, size, sha256 for large files or git blob sha1 for small ones)
FILES = [
    (WHISPER, "added_tokens.json", 34604, "e3d256c988462aa153dcabe2aa38b8e9b436c06f"),
    (WHISPER, "config.json", 1983, "708cca09e7e8a9364e444efe8b4f9c2691fc5f51"),
    (WHISPER, "generation_config.json", 3807, "38eda87a0b22fdb85af5dfa14cf065147337137a"),
    (WHISPER, "merges.txt", 493869, "6038932a2a1f09a66991b1c2adae0d14066fa29e"),
    (WHISPER, "model.safetensors", 290403936, "07cadb9f25677c8d50df603e66a98fbd842cce45047139baeb16e6219a1e807b"),
    (WHISPER, "normalizer.json", 52666, "dd6ae819ad738ac1a546e9f9282ef325c33b9ea0"),
    (WHISPER, "preprocessor_config.json", 184990, "c2048dfa9fd94a052e62e908d2c4dfb18534b4d2"),
    (WHISPER, "special_tokens_map.json", 2194, "bf69932dca4b3719b59fdd8f6cc1978109509f6c"),
    (WHISPER, "tokenizer.json", 2480466, "1e95340ff836fad1b5932e800fb7b8c5e6d78a74"),
    (WHISPER, "tokenizer_config.json", 282683, "d13b786c04765fb1a06492b53587752cd67665ea"),
    (WHISPER, "vocab.json", 835550, "d7016e21da8776c8a9d577d0f559600f09a240eb"),
    (PIPER, "en/en_GB/vctk/medium/en_GB-vctk-medium.onnx", 76952753,
     "4e9fc85ab9009385319fc6bae7f55577f8a2d7ee77fd9159a5500eb6531f41e6"),
    (PIPER, "en/en_GB/vctk/medium/en_GB-vctk-medium.onnx.json", 6637, "8b9509fc9e58d214f0092a662441b57de1427225"),
    (WHISPER_SMALL, "added_tokens.json", 34604, "e3d256c988462aa153dcabe2aa38b8e9b436c06f"),
    (WHISPER_SMALL, "config.json", 1967, "113bb3efe3a7396f2ea629eef12637bd8085238d"),
    (WHISPER_SMALL, "generation_config.json", 3868, "d3823179a367fa912e3b911b3d2e71ab2a028290"),
    (WHISPER_SMALL, "merges.txt", 493869, "6038932a2a1f09a66991b1c2adae0d14066fa29e"),
    (WHISPER_SMALL, "model.safetensors", 966995080, "1d7734884874f1a1513ed9aa760a4f8e97aaa02fd6d93a3a85d27b2ae9ca596b"),
    (WHISPER_SMALL, "normalizer.json", 52666, "dd6ae819ad738ac1a546e9f9282ef325c33b9ea0"),
    (WHISPER_SMALL, "preprocessor_config.json", 184990, "c2048dfa9fd94a052e62e908d2c4dfb18534b4d2"),
    (WHISPER_SMALL, "special_tokens_map.json", 2194, "bf69932dca4b3719b59fdd8f6cc1978109509f6c"),
    (WHISPER_SMALL, "tokenizer.json", 2480466, "1e95340ff836fad1b5932e800fb7b8c5e6d78a74"),
    (WHISPER_SMALL, "tokenizer_config.json", 282683, "d13b786c04765fb1a06492b53587752cd67665ea"),
    (WHISPER_SMALL, "vocab.json", 835550, "d7016e21da8776c8a9d577d0f559600f09a240eb"),
    (PIPER_IN, "hi/hi_IN/rohan/medium/hi_IN-rohan-medium.onnx", 63221984, "e82106e40596a508ee0fabea75cdcd0386cb2a7df87a26e81aef9b08d79eb592"),
    (PIPER_IN, "hi/hi_IN/rohan/medium/hi_IN-rohan-medium.onnx.json", 6357, "884e2c213efd6206bd2b97b69b9394fdeee0dc9d"),
    (PIPER_IN, "bn/bn_BD/google/medium/bn_BD-google-medium.onnx", 76782515, "825dd8c2315957e0287a14b9744eca1852a688bc369ae33cf8d005b28d9e4ab1"),
    (PIPER_IN, "bn/bn_BD/google/medium/bn_BD-google-medium.onnx.json", 6556, "c3106c5a937ddeb9ddb244b1e5787617bddda4eb"),
    (PIPER_IN, "mr/mr_IN/google/medium/mr_IN-google-medium.onnx", 76768179, "c6a6e32a2e0791e0651a2df6758c46d06f1edf7c7041a0c2671657836343ccf0"),
    (PIPER_IN, "mr/mr_IN/google/medium/mr_IN-google-medium.onnx.json", 6467, "07eb702c34b942a260b749429e1658920668e5ac"),
    (PIPER_IN, "ta/ta_IN/google/medium/ta_IN-google-medium.onnx", 76831667, "1a2c7e0e2aa79dc5992dd4c09a49e780d6604faa71b9e2219d0ea863c760f523"),
    (PIPER_IN, "ta/ta_IN/google/medium/ta_IN-google-medium.onnx.json", 7036, "31b23382d30a77c1677ed0152fa8852457932c9c"),
    (PIPER_IN, "te/te_IN/venkatesh/medium/te_IN-venkatesh-medium.onnx", 63516050, "dfaa5b7833cd48d946f3fe18c9c934aaa4e8590aac6922fddf34783a694c3c87"),
    (PIPER_IN, "te/te_IN/venkatesh/medium/te_IN-venkatesh-medium.onnx.json", 4973, "319f97853e9036e84422299b434d25c561b7a450"),
    (PIPER_IN, "kn/kn_IN/google/medium/kn_IN-google-medium.onnx", 76841907, "f64afb21c0545537f03606f86ea9870235184da53947b4f7c3d4286fb5a9a7b3"),
    (PIPER_IN, "kn/kn_IN/google/medium/kn_IN-google-medium.onnx.json", 7148, "9e122930e3539825f092ee096d944ddd044b4624"),
    (PIPER_IN, "ml/ml_IN/arjun/medium/ml_IN-arjun-medium.onnx", 63221984, "c8757f68de367318b550f9aaf792fda42c38fb818e6969ca6698d7e6fe6f783e"),
    (PIPER_IN, "ml/ml_IN/arjun/medium/ml_IN-arjun-medium.onnx.json", 6243, "3dabe46a2535d67f2760b526f6b630934c63afe4"),
    (PIPER_IN, "gu/gu_IN/google/medium/gu_IN-google-medium.onnx", 76821427, "3286099de6e8850145f4a0fc8e4b294b7f3120af77e756e4fa71b4329bbb04d7"),
    (PIPER_IN, "gu/gu_IN/google/medium/gu_IN-google-medium.onnx.json", 7060, "7e2f1fddfa9f9ada72db02260590dfbba59b331e"),
    (PIPER_IN, "ur/ur_PK/fasih/medium/ur_PK-fasih-medium.onnx", 64832023, "dd90575d8729222b1a90b3fc7137118588f7e3c89c41e4b88dfc8e4194313522"),
    (PIPER_IN, "ur/ur_PK/fasih/medium/ur_PK-fasih-medium.onnx.json", 3237, "457e901eb0d55e50a564d11fcf5e2de04ac66601"),
]


def digest(data: bytes, expected: str) -> str:
    if len(expected) == 64:
        return hashlib.sha256(data).hexdigest()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def fetch(source, path: str, size: int, expected: str) -> str:
    repo, revision, folder = source
    out = TARGET / folder / Path(path).name
    if out.exists() and out.stat().st_size == size and digest(out.read_bytes(), expected) == expected:
        return f"kept {out.name}"
    url = f"https://huggingface.co/{repo}/resolve/{revision}/{path}"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if len(data) != size or digest(data, expected) != expected:
        raise SystemExit(f"{path}: size or hash mismatch; nothing kept")
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(out.suffix + ".part")
    part.write_bytes(data)
    part.replace(out)
    return f"downloaded {out.name}"


def main() -> int:
    for row in FILES:
        print(fetch(*row))
    print(f"Speech models ready in {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
