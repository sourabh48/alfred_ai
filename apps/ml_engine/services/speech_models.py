"""Offline speech files (AI-18, ASSIST2-008): Whisper, the Piper voices and the small Python runtime Piper runs in.

Every file is pinned and checked by size and hash before it is kept. Piper is GPL-3.0: it is fetched from PyPI onto
this PC and runs as a separate program, so ALFRED itself never contains or redistributes it. No Django import here:
scripts/download_speech_models.py uses this module from a checkout too.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import tarfile
import threading
import urllib.request
import zipfile
from pathlib import Path

WHISPER = ("openai/whisper-base", "e37978b90ca9030d5170a5c07aadb050351a65bb", "whisper-base")
PIPER = ("rhasspy/piper-voices", "e7229f7d33a10e145e109b886d661984201ac3c4", "piper")
# APP2-014 (downloads owner-approved 2026-12-03, official sources only): the larger multilingual Whisper and one Piper
# voice for each Indian language Piper covers.
WHISPER_SMALL = ("openai/whisper-small", "973afd24965f72e36ca33b3055d56a652f456b4d", "whisper-small")
PIPER_IN = ("rhasspy/piper-voices", "670c4b326e8dfbdbbe6c14a9c5f56d4bb93dcd05", "piper")
# Optional "better listening" (owner 2026-12-17, "build the missing pieces"; MIT): on 2026-12-17 it heard Indian speech far
# better than whisper-small (Hindi 100%, Kannada 90%, Malayalam 52% against 28%) but took about 20 s a sentence on this
# PC's processor, so it is a separate download the owner chooses.
WHISPER_TURBO = ("openai/whisper-large-v3-turbo", "41f01f3fe87f28c78e2fbf8b568835947dd65ed9", "whisper-large-v3-turbo")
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

BETTER = [
    (WHISPER_TURBO, "added_tokens.json", 34648, "1b33526d33aaa60d79f78ae8651dae50b730185a"),
    (WHISPER_TURBO, "config.json", 1256, "ad2f44ff1ed66e12765b2392dc041469db91a462"),
    (WHISPER_TURBO, "generation_config.json", 3772, "cbe752958dc3e4671b0e0220aa1c545423a6d5f5"),
    (WHISPER_TURBO, "merges.txt", 493869, "6038932a2a1f09a66991b1c2adae0d14066fa29e"),
    (WHISPER_TURBO, "normalizer.json", 52666, "dd6ae819ad738ac1a546e9f9282ef325c33b9ea0"),
    (WHISPER_TURBO, "preprocessor_config.json", 340, "931c77a740890c46365c7ae0c9d350ba3cca908f"),
    (WHISPER_TURBO, "special_tokens_map.json", 2186, "312bc106291bb51bf2cc1648df070bef963a0639"),
    (WHISPER_TURBO, "tokenizer.json", 2710337, "17456db595adc78a973f97d69d8cb50bc87c0b1c"),
    (WHISPER_TURBO, "tokenizer_config.json", 282843, "06ffdc8308eae6bb7bd1fdd81e94b0a881a539ab"),
    (WHISPER_TURBO, "vocab.json", 1036558, "0f3456460629e21d559c6daa23ab6ce3644e8271"),
    (WHISPER_TURBO, "model.safetensors", 1617824864, "542566a422ae4f3fd23f1ba11add198fca01bbf82e66e6a2857b3f608b1eb9d1"),
]

# ASSIST2-008 (owner 2026-12-17, "Bundle Piper"): the installed app cannot run `python -m piper`, and the last standalone
# piper.exe refuses eight of the ten voices, so Piper runs in the official embeddable Python with only what it imports.
RUNTIME = [  # (url, file name, size, sha256)
    ("https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip", "python-3.12.10-embed-amd64.zip",
     11133606, "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"),
    ("https://files.pythonhosted.org/packages/12/9c/c736d1961cf9ce0655278731b9430df41892ca2ded7b09dabcb340612158/"
     "piper_tts-1.8.0-cp39-abi3-win_amd64.whl", "piper_tts-1.8.0-cp39-abi3-win_amd64.whl",
     34119688, "5da9bfdb05dfe15da3536859d422e605483ffa6d2b3ec2c5b9593bae6b5aa6a4"),
    ("https://files.pythonhosted.org/packages/8b/f4/6b89e297b93704345f0f3f8c62229bee323ef25682a3f9b4f89a39324950/"
     "onnxruntime-1.24.4-cp312-cp312-win_amd64.whl", "onnxruntime-1.24.4-cp312-cp312-win_amd64.whl",
     12596856, "535b29475ca42b593c45fbb2152fbf1cdf3f287315bf650e6a724a0a1d065cdb"),
    ("https://files.pythonhosted.org/packages/16/2e/86f24451c2d530c88daf997cb8d6ac622c1d40d19f5a031ed68a4b73a374/"
     "numpy-1.26.4-cp312-cp312-win_amd64.whl", "numpy-1.26.4-cp312-cp312-win_amd64.whl",
     15517754, "08beddf13648eb95f8d867350f6a018a4be2e5ad54c8d8caed89ebca558b2818"),
    ("https://files.pythonhosted.org/packages/9a/70/875f4a23bfc4731703a5835487d0d2fb999031bd415e7d17c0ae615c18b7/"
     "pathvalidate-3.3.1-py3-none-any.whl", "pathvalidate-3.3.1-py3-none-any.whl",
     24305, "5263baab691f8e1af96092fa5137ee17df5bdfbd6cff1fcac4d6ef4bc2e1735f"),
]
# L3-WAKE "Hey ALFRED" (owner approved 2026-12-22): the official sherpa-onnx keyword model (Apache-2.0, README inside),
# from the project's GitHub release. Only the int8 model and its tokens are kept.
WAKE = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
        17626723, "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a")
WAKE_FILES = {  # name: (size, sha256)
    "tokens.txt": (5006, "fd2ded4050a55d2b1578870ba8697d02371980217806b7558bd0a5cc60f3ba53"),
    "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx": (4807159, "1e721676515bcd42a186979733981213c66c80db680e1cc582dfedf3be76e678"),
    "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx": (277985, "e40ff43297abe815e8898494c17e71bba2152d9d40fa3eb803f75d0f7533329a"),
    "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx": (163380, "eae9da0c7e1e6c6a3f4cc42d167899c388f6c6701b94cb96320e4f55df79624c"),
    "README.md": (726, "74e42d37d63acd2366b042151d576fcc0c4917a41de339414a37f1e79f4e80e2"),
}
PTH = "python312.zip\n.\nLib\\site-packages\n"  # the embeddable Python ignores PYTHONPATH once this file exists
_lock = threading.Lock()
_job: dict = {}


def digest(data: bytes, expected: str) -> str:
    if len(expected) == 64:
        return hashlib.sha256(data).hexdigest()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _get(url: str, size: int, expected: str, opener) -> bytes:
    with opener(url, timeout=60) as response:
        data = response.read()
    if len(data) != size or digest(data, expected) != expected:
        raise ValueError(f"{url.rsplit('/', 1)[-1]}: size or hash mismatch; nothing kept")
    return data


def fetch(target: Path, source, path: str, size: int, expected: str, opener=urllib.request.urlopen) -> str:
    repo, revision, folder = source
    out = Path(target) / folder / Path(path).name
    if out.exists() and out.stat().st_size == size and digest(out.read_bytes(), expected) == expected:
        return f"kept {out.name}"
    data = _get(f"https://huggingface.co/{repo}/resolve/{revision}/{path}", size, expected, opener)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(out.suffix + ".part")
    part.write_bytes(data)
    part.replace(out)
    return f"downloaded {out.name}"


def runtime_folder(target: Path) -> Path:
    return Path(target) / "piper" / "runtime"


def runtime_ready(target: Path) -> bool:
    folder = runtime_folder(target)
    return (folder / "python.exe").is_file() and (folder / "Lib" / "site-packages" / "piper").is_dir()


def _extract(data: bytes, destination: Path) -> None:
    root = destination.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if not (root / name).resolve().is_relative_to(root):
                raise ValueError(f"{name}: archive path leaves its folder; nothing kept")
        archive.extractall(root)


def install_runtime(target: Path, opener=urllib.request.urlopen) -> str:
    """Build the runtime beside the voices in a .part folder and swap it in only when every file checked out."""
    if runtime_ready(target):
        return "kept the Piper runtime"
    final = runtime_folder(target)
    part = final.with_name("runtime.part")
    shutil.rmtree(part, ignore_errors=True)
    try:
        (part / "Lib" / "site-packages").mkdir(parents=True)
        for url, name, size, expected in RUNTIME:
            _extract(_get(url, size, expected, opener), part if name.endswith(".zip") else part / "Lib" / "site-packages")
        (part / "python312._pth").write_text(PTH, encoding="utf-8")
        shutil.rmtree(final, ignore_errors=True)
        part.replace(final)
    finally:
        shutil.rmtree(part, ignore_errors=True)
    return "installed the Piper runtime"


def _kept(path: Path, size: int, expected: str) -> bool:
    return path.is_file() and path.stat().st_size == size and digest(path.read_bytes(), expected) == expected


def install_wake(target: Path, opener=urllib.request.urlopen) -> str:
    folder = Path(target) / "wake-word"
    if all(_kept(folder / name, *pin) for name, pin in WAKE_FILES.items()):
        return "kept the wake-word model"
    found = {}
    with tarfile.open(fileobj=io.BytesIO(_get(*WAKE, opener)), mode="r:bz2") as archive:
        for member in archive.getmembers():  # read by name only: nothing in the archive chooses where a file goes
            name = member.name.rsplit("/", 1)[-1]
            if name in WAKE_FILES and member.isfile():
                found[name] = archive.extractfile(member).read()
    for name, (size, expected) in WAKE_FILES.items():
        if len(found.get(name, b"")) != size or digest(found[name], expected) != expected:
            raise ValueError(f"{name}: size or hash mismatch; nothing kept")
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in found.items():
        part = folder / (name + ".part")
        part.write_bytes(data)
        part.replace(folder / name)
    return "installed the wake-word model"


def download_all(target: Path, progress=lambda done, total: None, opener=urllib.request.urlopen, better=False, wake=False) -> list[str]:
    if wake:
        done = [install_wake(target, opener)]
        progress(1, 1)
        return done
    if better:  # only the larger Whisper; the voices come from the main download
        done = []
        for row in BETTER:
            done.append(fetch(target, *row, opener=opener))  # shortcut: holds the 1.6 GB file in memory once; stream it if that bites
            progress(len(done), len(BETTER))
        return done
    total, done = len(FILES) + 1, []
    for row in FILES:
        done.append(fetch(target, *row, opener=opener))
        progress(len(done), total)
    done.append(install_runtime(target, opener))
    progress(total, total)
    return done


def start(target: Path, better=False, wake=False) -> dict:
    """Settings > Microphone and speakers: one background download at a time; files already kept are skipped."""
    with _lock:
        if _job.get("state") == "downloading":
            return dict(_job)
        _job.clear()
        _job.update(state="downloading", done=0, total=1 if wake else len(BETTER) if better else len(FILES) + 1, better=better, wake=wake)

    def run():
        try:
            download_all(target, lambda done, total: _job.update(done=done, total=total), better=better, wake=wake)
            _job.update(state="done")
        except Exception as exc:  # shown to the owner; a partial download is resumed by the next press
            _job.update(state="failed", detail=str(exc) if isinstance(exc, ValueError) else
                        "The download stopped. Check the internet connection, then press Download again.")
    threading.Thread(target=run, name="speech-download", daemon=True).start()
    return dict(_job)


def job() -> dict:
    return dict(_job)
