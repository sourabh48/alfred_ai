"""ASSIST2-032: a folder of the person's own notes that Ask ALFRED can read (owner 2026-12-23).

The person names one folder of Markdown or text files on this PC, such as a notes app's vault. ALFRED only ever reads it:
nothing is copied, changed, indexed on disk or sent out, and passages go to this PC's own model with a chat question that is
about them. Notes are found by words, and by meaning once this PC's small model has read them; those vectors live in memory
only, so after a restart the first question starts the reading again. Hidden folders, links that lead outside, and files
still in the cloud are skipped.
"""
from __future__ import annotations

import os
import re
import stat
import threading
import time
from math import log
from pathlib import Path

from django.conf import settings

from .chat_reminders import _store

KEY = "notes_folder"
KINDS = {".md", ".markdown", ".txt"}
MOST_FILES, MOST_BYTES, FILE_BYTES = 2000, 32 * 1024 * 1024, 256 * 1024
PASSAGE = 900
MOST_PASSAGES = 6000  # read for meaning, newest notes first; the rest are found by words
NOT_HERE = stat.FILE_ATTRIBUTE_OFFLINE | 0x00400000  # recall on data access: reading would download it
ASKED = re.compile(r"\b(?:my|the)\s+notes?\b|\bnotes?\s+(?:say|about|on)\b|\bdid\s+i\s+(?:write|note)\b|\bi\s+(?:wrote|noted)\b", re.I)
COMMON = set("""a about all am an and any are as at be been but by can could did do does for from get give had has have how i if in into is it its me my mine
note notes noted no not of on or our please say says show so tell that the their them then there these they this to us was we were what when where which who
why will with would write wrote you your""".split())
_texts = {}  # path -> (changed, size, text); this process only
_meaning = {}  # path -> (changed, size, model, unit vectors in passage order); this process only
_learning = threading.Lock()


class NotesError(ValueError):
    pass


def _words(text):
    return [word for word in re.findall(r"[^\W_]+", text.casefold()) if len(word) > 1]


def _inside(path, parent):
    return path == parent or parent in path.parents


def folder(user):
    from .persistent_memory import _owner
    store = _store()
    with store._transaction() as db:
        return store._sync_state(db, _owner(user)).get(KEY)


def own_folder(path, what):
    """The folder the person typed, after checking it is an ordinary local folder and not a drive, a user folder or a program's."""
    text = str(path).strip().strip('"')
    if len(text) > 400 or text.startswith(("\\\\", "//")) or not re.match(r"^[A-Za-z]:[\\/]", text):
        raise NotesError(f"Paste the folder's full path on this PC, like D:\\{what.capitalize()}.")
    try:
        root = Path(text).resolve(strict=True)
    except (OSError, RuntimeError):
        raise NotesError("That folder was not found on this PC.") from None
    private = [Path(value).resolve() for value in (os.environ.get("ALFRED_DATA_DIR"), settings.BASE_DIR, settings.ALFRED_MEMORY_DIR, os.environ.get("SystemRoot"),
               os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramW6432"), os.environ.get("ProgramData"), os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")) if value]
    if (not root.is_dir() or str(root).startswith("\\\\") or root.parent == root or root == Path.home().resolve()
            or any(_inside(root, place) or _inside(place, root) for place in private)):
        raise NotesError(f"Choose the {what} folder itself, not a whole drive, your user folder, or a Windows or ALFRED folder.")
    return root


def choose(user, path):
    """Keep the folder (or forget it with an empty path) after checking it is an ordinary local folder of notes."""
    from .persistent_memory import _owner
    chosen = None
    if path:
        chosen = str(own_folder(path, "notes"))
        if not _files(chosen):
            raise NotesError("There are no Markdown or text notes in that folder.")
    _meaning.clear()
    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        state = store._sync_state(db, owner)
        state[KEY] = chosen
        store._write_sync_state(db, owner, state)
    return status(user)


def status(user):
    path = folder(user)
    return {"path": path, "notes": len(_files(path)) if path else 0, "most": MOST_FILES}


def _files(path):
    root, found, total = Path(path), [], 0
    for place, folders, names in os.walk(root, followlinks=False):
        folders[:] = sorted(name for name in folders if not name.startswith(".") and not os.path.isjunction(os.path.join(place, name)))
        for name in sorted(names):
            file = Path(place, name)
            if name.startswith(".") or file.suffix.lower() not in KINDS:
                continue
            try:
                info = file.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_file_attributes & NOT_HERE or info.st_size > FILE_BYTES:
                continue
            total += info.st_size
            if len(found) >= MOST_FILES or total > MOST_BYTES:
                return found
            found.append((file, info.st_mtime_ns, info.st_size))
    return found


def _read(file, changed, size):
    saved = _texts.get(file)
    if saved is None or saved[:2] != (changed, size):
        try:
            saved = (changed, size, file.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            return ""
        if len(_texts) > 2 * MOST_FILES:
            _texts.clear()
        _texts[file] = saved
    return saved[2]


def _passages(text):
    """Paragraphs joined up to about PASSAGE characters, so a heading stays with what it heads."""
    held = ""
    for part in re.split(r"\n\s*\n", text):
        for piece in (part[i:i + PASSAGE] for i in range(0, len(part), PASSAGE)):
            if held and len(held) + len(piece) > PASSAGE:
                yield held
                held = ""
            held = f"{held}\n\n{piece}".strip()
    if held:
        yield held


def _learn(files, embedder):
    """Read new and changed notes for meaning, giving way to chats."""
    import numpy
    from .ai_lane import BACKGROUND, marked
    from .local_embeddings import EmbeddingUnavailable
    try:
        with marked(BACKGROUND):
            model, left = f"{embedder.model}@{embedder._digest()}", MOST_PASSAGES
            for file, changed, size in sorted(files, key=lambda entry: -entry[1]):
                saved = _meaning.get(file)
                if saved is None or saved[:3] != (changed, size, model):
                    parts = [f"{file.stem}\n{part}" for part in _passages(_read(file, changed, size))][:left]
                    found = [vector for at in range(0, len(parts), 16) for vector in embedder.embed_many(parts[at:at + 16])[0]]
                    vectors = numpy.asarray(found, dtype="<f4")
                    saved = _meaning[file] = (changed, size, model, vectors / numpy.linalg.norm(vectors, axis=1, keepdims=True) if found else vectors)
                left -= len(saved[3])
                if left <= 0:
                    break
    except EmbeddingUnavailable:
        pass  # words still find notes; the next question tries again
    finally:
        _learning.release()


def _learn_soon(files, embedder):
    if _learning.acquire(blocking=False):
        threading.Thread(target=_learn, args=(files, embedder), daemon=True).start()


def _by_meaning(files, query):
    """(closeness, file, passage) of the passages plainly about the question, closest first."""
    import numpy
    from .document_corpus import CHAT_FLOOR, MEANING_SECONDS, OWN, OWN_FLOOR
    from .local_embeddings import EmbeddingUnavailable
    embedder = _store().embedder
    known = [(entry, _meaning.get(entry[0])) for entry in files]
    if any(saved is None or saved[:2] != entry[1:] for entry, saved in known):
        _learn_soon(files, embedder)
    known = [(entry, saved) for entry, saved in known if saved and saved[:2] == entry[1:] and len(saved[3])]
    if not known:
        return []
    try:
        vector, model = embedder.embed(query, deadline=time.monotonic() + MEANING_SECONDS)
    except EmbeddingUnavailable:
        return []
    vector = numpy.asarray(vector, dtype="<f4")
    vector, floor, found = vector / numpy.linalg.norm(vector), OWN_FLOOR if OWN.search(query) else CHAT_FLOOR, []
    for entry, saved in known:
        if saved[2] != model:
            continue
        close = saved[3] @ vector
        best = int(close.argmax())
        if close[best] >= floor:
            found.append((float(close[best]), entry[0], list(_passages(_read(*entry)))[best]))
    return sorted(found, key=lambda hit: (-hit[0], str(hit[1])))


def for_chat(user, query, *, limit=3):
    """The passages of the person's notes that hold most of what the question asks about, then those closest in meaning; usually none."""
    path = folder(user)
    terms = set(_words(query)) - COMMON
    if not path or not terms or not Path(path).is_dir():
        return []
    passages, files = [], _files(path)
    for file, changed, size in files:
        text, title = _read(file, changed, size), set(_words(file.stem))
        if not (terms & title) and not any(term in text.casefold() for term in terms):
            passages.append(None)
            continue
        passages += [(file, part, terms & (title | set(_words(part)))) for part in _passages(text)]
    held = [entry for entry in passages if entry and entry[2]]
    weight = {term: log((len(passages) + 1) / (sum(term in entry[2] for entry in held) + 0.5)) for term in terms}
    whole, asked = sum(weight.values()), bool(ASKED.search(query))
    scored = [(sum(weight[term] for term in found), file, part) for file, part, found in held if asked or len(found) >= 2]
    kept = sorted((entry for entry in scored if entry[0] >= (0.34 if asked else 0.6) * whole), key=lambda entry: (-entry[0], str(entry[1])))
    hits = [(file, part) for _, file, part in kept[:limit]]
    if len(hits) < limit:
        hits += [(file, part) for _, file, part in _by_meaning(files, query) if (file, part) not in hits][:limit - len(hits)]
    return [{"name": str(file.relative_to(path)), "excerpt": part} for file, part in hits]
