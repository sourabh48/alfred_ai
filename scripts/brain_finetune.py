"""Nightly fine-tuning of a small local model from ALFRED's central brain (owner approval 2026-11-20).

ALFRED exports one owner's brain examples to a private file, then starts this script in a separate Python with
PyTorch. AMD's ROCm build for the owner's RX 6700 XT (gfx1031, owner approval 2026-11-20) trains on the GPU in about
1 s a step; the CPU build takes about 20 s. This script never imports Django, never downloads anything (the base model
must already be on disk) and deletes the exported examples when it ends. The result is imported into the local Ollama
as `alfred-brain`, and the Travel reader uses it only when it reads the held-back examples at least as well.
Since 2026-12-13 the base is ALFRED's own trained 4B (alfred-4b's 16-bit master), so each night builds on it.
Since 2026-12-17 it can be alfred-q35b's master (Qwen3.5-4B, which also reads photos): the night's adapter is merged into
that full checkpoint, so the photo weights stay as they are, and the model is installed with its photo reader (mmproj).

Setup, once, with the owner's approval (2026-11-20). The app never installs these; they live only in that Python:
    py -3.12 -m venv F:/ALFRED/brain/venv
    F:/ALFRED/brain/venv/Scripts/python -m pip install <TORCH> --index-url https://download.pytorch.org/whl/cpu
    F:/ALFRED/brain/venv/Scripts/python -m pip install <PACKAGES>
or, for the AMD GPU (about 1.1 GB from AMD's stable index, tested 2026-11-20):
    py -3.12 -m venv F:/ALFRED/brain/gpu-venv
    F:/ALFRED/brain/gpu-venv/Scripts/python -m pip install --index-url https://stable.repo.amd.com/rocm/whl-next/ \
        "torch[device-gfx1031]==2.15.0+rocm10.2.0"
    F:/ALFRED/brain/gpu-venv/Scripts/python -m pip install <PACKAGES>
requirements-brain.txt names the same packages; TORCH and PACKAGES below are the exact versions installed and tested.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

TORCH = "torch==2.15.0"  # CPU build, from download.pytorch.org/whl/cpu
PACKAGES = ("transformers==5.23.0", "peft==0.22.0", "accelerate==1.16.0", "safetensors==0.8.0", "huggingface_hub==2.4.0",
            "sentencepiece==0.2.3")
# GGUF converter: llama.cpp v1.0.0 (MIT) source archive sha256 b8d90ec2be080e8834d05e4449793160d68d62518f614be4248d380f3b7c118b;
# keep convert_hf_to_gguf.py, conversion/ and gguf-py/ (pip install gguf-py, gguf 0.19.0) and name the script in
# ALFRED_BRAIN_CONVERTER.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # started detached, so a console child would open its own window
MODEL_NAME = "alfred-brain"
EPOCHS = 2
MAX_TOKENS = 2048  # the travel reader's instructions and schema alone are about 900 tokens
IDLE_AFTER_MS = 2 * 60 * 1000  # no keyboard or mouse for 2 minutes: the PC is free (owner 2026-12-10)
REST = {"idle": 0.0, "active": 0.5, "fullscreen": 2.0}  # rest after each step, as a multiple of the step's own time
SAVE_SECONDS = 15 * 60  # a crash or restart loses at most this much training (two runs died mid-way on 2026-12-18)


def pc_use(idle_ms, fullscreen):
    """How the owner is using the PC: a full-screen app in front (a game or a video) wins over recent input."""
    if fullscreen:
        return "fullscreen"
    return "idle" if idle_ms >= IDLE_AFTER_MS else "active"


def read_pc_use():  # pragma: no cover - reads the live Windows desktop
    """Windows only: ms since the last keyboard or mouse input, and whether the window in front covers its monitor."""
    if sys.platform != "win32":
        return "idle"
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32

    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    last = LastInput(ctypes.sizeof(LastInput))
    idle_ms = (ctypes.windll.kernel32.GetTickCount() - last.dwTime) & 0xFFFFFFFF if user32.GetLastInputInfo(ctypes.byref(last)) else 0
    fullscreen, window = False, user32.GetForegroundWindow()
    name = ctypes.create_unicode_buffer(64)
    if window and user32.GetClassNameW(window, name, 64) and name.value not in ("Progman", "WorkerW", "Shell_TrayWnd"):
        rect, info = wintypes.RECT(), MonitorInfo(ctypes.sizeof(MonitorInfo))
        monitor = user32.MonitorFromWindow(window, 2)  # MONITOR_DEFAULTTONEAREST
        if user32.GetWindowRect(window, ctypes.byref(rect)) and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            m = info.rcMonitor
            fullscreen = rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom
    return pc_use(idle_ms, fullscreen)


def fingerprint(chats_file, base, epochs, replay=()):
    """Saved progress fits only the same examples, base model and settings; anything else starts again. System prompts are
    left out: they carry today's date, so a run that crossed midnight lost its save (2026-12-23)."""
    rows = [json.loads(line) for line in Path(chats_file).read_text(encoding="utf-8").splitlines() if line.strip()]
    digest = hashlib.sha256(json.dumps([[m for m in row["messages"] if m["role"] != "system"] for row in rows]).encode())
    digest.update(json.dumps([str(Path(base).resolve()), epochs, MAX_TOKENS, list(replay)]).encode())
    return digest.hexdigest()


def replay_sample(path, count):
    """The same `count` general examples every run (fixed seed), so a resumed run trains on exactly what it started with."""
    import random
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [{"messages": row["messages"]} for row in rows if row.get("messages")]
    return random.Random(0).sample(rows, min(count, len(rows)))


def resume_point(resume, mark):
    """(epoch, index, steps, losses) to carry on from, or None. A save is complete once progress.json is written
    (last), so a crash while replacing the previous save leaves the new one in its .part folder. Other progress is deleted."""
    part = Path(resume).with_name(Path(resume).name + ".part")
    for folder in (Path(resume), part):
        try:
            saved = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
            if saved["fingerprint"] == mark:
                if folder == part:
                    shutil.rmtree(resume, ignore_errors=True)
                    part.rename(resume)
                return saved["epoch"], saved["index"], saved["steps"], saved["losses"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    shutil.rmtree(resume, ignore_errors=True)
    shutil.rmtree(part, ignore_errors=True)
    return None


def write_status(path, **values):
    Path(path).write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(), **values}, indent=1), encoding="utf-8")


def train(chats, base, out_dir, *, epochs=EPOCHS, vram_fraction=0.45, resume=None, mark=None, progress=None):  # pragma: no cover - needs the separate PyTorch stack
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.set_num_threads(max(1, (os.cpu_count() or 2) - 1))  # leave a core for the owner
    # A GPU build of PyTorch (AMD ROCm, owner approval 2026-11-20) trains on the card with a half-precision base, leaving
    # room beside Ollama's model in 12 GB; the LoRA weights stay full precision. The CPU build keeps full precision.
    device = "cuda" if torch.cuda.is_available() else "cpu"
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True)
    if device == "cuda":
        # On Windows every card allocation is also charged to system memory: uncapped training filled the 12 GB card
        # and the commit limit (42.4/43.1 GB beside a game) and crashed the PC (2026-12-10). Capped at 45% with
        # gradient checkpointing it peaked at 5 GB and ran beside a game.
        # The 4B base needs about 9.6 GB (0.92 of the card, measured 2026-12-12); the keeper frees the card first.
        torch.cuda.set_per_process_memory_fraction(vram_fraction)
    # Straight to the card: staging a 9 GB Qwen3.5 in RAM first left 0.4 GB free on this 16 GB PC (2026-12-16).
    model = AutoModelForCausalLM.from_pretrained(base, local_files_only=True, device_map=device,
                                                 torch_dtype=torch.float16 if device == "cuda" else torch.float32)
    if device == "cuda":
        model.config.use_cache = False
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(r=8, lora_alpha=16, lora_dropout=0.05, task_type="CAUSAL_LM",
                                             # Qwen3.5's linear-attention layers use out_proj and in_proj_*; Qwen3 has none
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "out_proj", "in_proj_qkv", "in_proj_z"]))
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=2e-4)
    losses, use, steps, at = [], read_pc_use(), 0, (0, 0)
    found = resume_point(resume, mark) if resume else None
    if found:
        from peft import set_peft_model_state_dict
        from safetensors.torch import load_file
        epoch, index, steps, losses = found
        set_peft_model_state_dict(model, load_file(str(Path(resume) / "adapter" / "adapter_model.safetensors"), device=device))
        optimizer.load_state_dict(torch.load(Path(resume) / "optimizer.pt", map_location=device, weights_only=True))
        at = (epoch, index)
    model.train()
    saved = time.monotonic()

    def save(epoch, index):
        part = Path(resume).with_name(Path(resume).name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        model.save_pretrained(part / "adapter")  # the LoRA weights only, a few MB
        torch.save(optimizer.state_dict(), part / "optimizer.pt")
        (part / "progress.json").write_text(json.dumps({"fingerprint": mark, "epoch": epoch, "index": index, "steps": steps,
                                                        "losses": losses}), encoding="utf-8")
        shutil.rmtree(resume, ignore_errors=True)
        part.rename(resume)
        if progress:
            progress(epoch * len(chats) + index, epochs * len(chats))

    for epoch in range(epochs):
        for index, chat in enumerate(chats):
            if (epoch, index) < at:
                continue  # done before the last stop
            if resume and time.monotonic() - saved > SAVE_SECONDS:
                save(epoch, index)
                saved = time.monotonic()
            started = time.monotonic()
            thinks = bool(chat["messages"][-1].get("reasoning_content"))  # an empty think block otherwise, as the app asks
            text = tokenizer.apply_chat_template(chat["messages"], tokenize=False, enable_thinking=thinks)
            asked = tokenizer.apply_chat_template(chat["messages"][:-1], tokenize=False, add_generation_prompt=True, enable_thinking=thinks)
            batch = tokenizer(text, return_tensors="pt", truncation=True, max_length=MAX_TOKENS).to(device)
            labels, start = batch["input_ids"].clone(), len(tokenizer(asked).input_ids)
            if start >= labels.shape[1] - 1:
                continue  # no answer left after truncation
            labels[:, :start] = -100  # learn the answer only, not the instructions it was given
            try:
                keep = labels.shape[1] - start + 1  # score the answer only: the prompt's whole-vocabulary scores overflowed the cap
                loss = model(**batch, labels=labels[:, -keep:], logits_to_keep=keep).loss
                loss.backward()
                optimizer.step()
            except torch.OutOfMemoryError:  # one example too long for the cap: skip it, never fill the card
                optimizer.zero_grad()
                torch.cuda.empty_cache()
                continue
            optimizer.zero_grad()
            losses.append(float(loss))
            steps += 1
            if steps % 20 == 0:
                use = read_pc_use()  # full speed when the PC is free, a share of the card while the owner uses it
            time.sleep(REST[use] * (time.monotonic() - started))
    del optimizer
    if resume:
        shutil.rmtree(resume, ignore_errors=True)  # finished: the next run starts from the merged model
        shutil.rmtree(Path(resume).with_name(Path(resume).name + ".part"), ignore_errors=True)
    if reads_photos(base):
        adapter = Path(out_dir).parent / "adapter"
        model.save_pretrained(adapter)  # a few MB
        del model
        if device == "cuda":
            torch.cuda.empty_cache()
        merge_into_checkpoint(base, adapter, out_dir)
        shutil.rmtree(adapter, ignore_errors=True)
        return round(sum(losses[-len(chats):]) / max(1, len(chats)), 4)
    # Merge on the processor: copying the merged model off the card hit "unspecified launch failure" (2026-12-09).
    # bfloat16, not float32: a 4B in float32 needs 16 GB, all of this PC's memory (merged in bfloat16 2026-12-12).
    model = model.to("cpu", torch.bfloat16)
    if device == "cuda":
        torch.cuda.empty_cache()  # frees the card for Ollama's scoring
    merged = model.merge_and_unload()
    merged.save_pretrained(out_dir, safe_serialization=True)
    tokenizer.save_pretrained(out_dir)
    return round(sum(losses[-len(chats):]) / max(1, len(chats)), 4)


def reads_photos(base):
    return "vision_config" in json.loads((Path(base) / "config.json").read_text(encoding="utf-8"))


def merge_into_checkpoint(base, adapter, out):  # pragma: no cover - needs the separate PyTorch stack
    """Add the adapter to the full Qwen3.5 checkpoint one shard at a time on the processor (16 GB RAM); the photo weights
    and every config file are kept, so llama.cpp converts it as before (alfred-q35b, 2026-12-16)."""
    from safetensors.torch import load_file, save_file
    config = json.loads((Path(adapter) / "adapter_config.json").read_text(encoding="utf-8"))
    scale, pairs = config["lora_alpha"] / config["r"], {}
    for key, value in load_file(str(Path(adapter) / "adapter_model.safetensors")).items():
        stem, part = key.rsplit(".lora_", 1)  # base_model.model.model.layers.3.self_attn.q_proj.lora_A.weight
        name = stem.replace("base_model.model.model.", "model.language_model.", 1) + ".weight"
        pairs.setdefault(name, {})[part.split(".")[0]] = value.float()
    Path(out).mkdir(parents=True, exist_ok=True)
    for item in Path(base).iterdir():
        if item.is_file() and item.suffix != ".safetensors":
            shutil.copy2(item, Path(out) / item.name)
    done = set()
    for shard_file in sorted(Path(base).glob("*.safetensors")):
        shard = load_file(str(shard_file))
        for name, ab in pairs.items():
            if name in shard:
                shard[name] = (shard[name].float() + scale * (ab["B"] @ ab["A"])).to(shard[name].dtype)
                done.add(name)
        save_file(shard, str(Path(out) / shard_file.name), metadata={"format": "pt"})
        del shard
    if set(pairs) - done:
        raise RuntimeError(f"adapter weights with no base weight: {sorted(set(pairs) - done)[:3]}")


def modelfile(gguf, base):
    """The Ollama recipe: a photo-reading base keeps its photo reader (an mmproj*.gguf beside the base) and Qwen3.5's
    own prompt format and tool parser, the way alfred-q35b was installed (2026-12-16)."""
    if not reads_photos(base):
        return f"FROM {Path(gguf).resolve()}\n"
    reader = next(iter(sorted(Path(base).glob("mmproj*.gguf")) + sorted(Path(base).parent.glob("mmproj*.gguf"))), None)
    if reader is None:
        raise FileNotFoundError("no mmproj*.gguf photo reader beside the base model")
    return (f"FROM {Path(gguf).resolve()}\nFROM {reader.resolve()}\nRENDERER qwen3.5\nPARSER qwen3.5\n"
            "PARAMETER temperature 0\n")


def _filled(answer):
    if not isinstance(answer, dict):
        return {}
    return {key: sorted(str(v).casefold() for v in value) if isinstance(value, list) else
            value.casefold().strip() if isinstance(value, str) else value
            for key, value in answer.items() if value not in (None, "", [])}


def ask(url, model, messages, schema):
    """One reading from the local Ollama, with the options the travel reader uses."""
    body = json.dumps({"model": model, "messages": messages, "format": schema, "stream": False, "think": False,
                       "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 300}}).encode()
    with urllib.request.urlopen(urllib.request.Request(url.rstrip("/") + "/api/chat", body,
                                                       {"Content-Type": "application/json"}), timeout=300) as reply:
        return json.loads(json.loads(reply.read())["message"]["content"])


def score(url, model, held_back):
    """Shares of held-back messages the model reads exactly right (every stated field, nothing extra) and fails to answer readably."""
    right = failed = 0
    for item in held_back["items"]:
        try:
            right += _filled(ask(url, model, item["messages"], held_back["format"])) == _filled(item["expected"])
        except Exception:  # a failed or unreadable answer counts as wrong, and the reader then has nothing at all
            failed += 1
    total = max(1, len(held_back["items"]))
    return round(right / total, 4), round(failed / total, 4)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--chats", "--base", "--out", "--status", "--ollama", "--converter"):
        parser.add_argument(name, required=True)
    parser.add_argument("--model", default=MODEL_NAME)
    parser.add_argument("--epochs", type=int, default=EPOCHS)
    parser.add_argument("--vram-fraction", type=float, default=0.45, help="Share of the graphics card training may use")
    parser.add_argument("--held-back", help="Held-back examples; the switch needs the new model to score at least as well")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--replay", help="General examples mixed in so chat skills are not forgotten")
    parser.add_argument("--replay-count", type=int, default=600)
    args = parser.parse_args(argv)
    chats_file, out = Path(args.chats), Path(args.out)
    merged, gguf = out / "merged", out / f"{args.model}.gguf"
    try:
        chats = [json.loads(line) for line in chats_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        write_status(args.status, state="training", examples=len(chats))  # the owner's count: the keeper compares it nightly
        replay = replay_sample(args.replay, args.replay_count) if args.replay else []
        mixed = chats + replay
        __import__("random").Random(1).shuffle(mixed)  # interleaved, not all trips first; fixed so a resume matches
        loss = train(mixed, args.base, merged, epochs=args.epochs, vram_fraction=args.vram_fraction, resume=out / "resume",
                     mark=fingerprint(chats_file, args.base, args.epochs, (args.replay or "", len(replay))),
                     progress=lambda done, total: write_status(args.status, state="training", examples=len(chats), done=done, total=total))
        # Ollama 0.40.16 refused Qwen2 safetensors ("unsupported MLX architecture"); llama.cpp's GGUF imports (2026-11-20).
        # 8-bit: half the size of 16-bit and as good on ALFRED's tests, and faster (4B: 4.3 GB, 2026-12-13).
        subprocess.run([sys.executable, args.converter, str(merged), "--outtype", "q8_0", "--outfile", str(gguf)],
                       check=True, capture_output=True, encoding="utf-8", errors="replace", timeout=3600, creationflags=NO_WINDOW)
        shutil.rmtree(merged, ignore_errors=True)  # the GGUF replaces it; about 3 GB
        (out / "Modelfile").write_text(modelfile(gguf, args.base), encoding="utf-8")
        created = subprocess.run([args.ollama, "create", args.model, "-f", str(out / "Modelfile")],
                                 capture_output=True, encoding="utf-8", errors="replace", timeout=3600, creationflags=NO_WINDOW)
        if created.returncode != 0:
            write_status(args.status, state="ollama_import_failed", examples=len(chats), loss=loss, detail=(created.stderr or "")[-300:])
            return 4
        scores = None
        if args.held_back:
            held_back = json.loads(Path(args.held_back).read_text(encoding="utf-8"))
            write_status(args.status, state="scoring", examples=len(chats), loss=loss)
            current, current_failed = score(args.ollama_url, held_back["current_model"], held_back)
            new, new_failed = score(args.ollama_url, args.model, held_back)
            scores = {"current_model": held_back["current_model"], "held_back": len(held_back["items"]), "current": current,
                      "new": new, "current_failed": current_failed, "new_failed": new_failed}
        write_status(args.status, state="ready", examples=len(chats), loss=loss, model=args.model, scores=scores)
        return 0
    except Exception as exc:
        write_status(args.status, state="failed", detail=type(exc).__name__)
        return 5
    finally:
        chats_file.unlink(missing_ok=True)  # the private examples stay only in the encrypted vault
        if args.held_back:
            Path(args.held_back).unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
