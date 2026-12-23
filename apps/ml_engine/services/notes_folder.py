"""ASSIST2-032: a folder of the person's own notes that Ask ALFRED can read (owner 2026-12-23).

The person names one folder of Markdown or text files on this PC, such as a notes app's vault. ALFRED only ever reads it:
nothing is copied, changed, indexed on disk or sent out, and passages go to this PC's own model with a chat question that is
about them. Hidden folders, links that lead outside, and files still in the cloud are skipped.
shortcut: finds notes by words, not meaning; give notes the document vectors when questions miss them.
"""
from __future__ import annotations

import os
import re
import stat
from math import log
from pathlib import Path

from django.conf import settings

from .chat_reminders import _store

KEY = "notes_folder"
KINDS = {".md", ".markdown", ".txt"}
MOST_FILES, MOST_BYTES, FILE_BYTES = 2000, 32 * 1024 * 1024, 256 * 1024
PASSAGE = 900
NOT_HERE = stat.FILE_ATTRIBUTE_OFFLINE | 0x00400000  # recall on data access: reading would download it
ASKED = re.compile(r"\b(?:my|the)\s+notes?\b|\bnotes?\s+(?:say|about|on)\b|\bdid\s+i\s+(?:write|note)\b|\bi\s+(?:wrote|noted)\b", re.I)
COMMON = set("""a about all am an and any are as at be been but by can could did do does for from get give had has have how i if in into is it its me my mine
note notes noted no not of on or our please say says show so tell that the their them then there these they this to us was we were what when where which who
why will with would write wrote you your""".split())
_texts = {}  # path -> (changed, size, text); this process only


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


def choose(user, path):
    """Keep the folder (or forget it with an empty path) after checking it is an ordinary local folder of notes."""
    from .persistent_memory import _owner
    chosen = None
    if path:
        text = str(path).strip().strip('"')
        if len(text) > 400 or text.startswith(("\\\\", "//")) or not re.match(r"^[A-Za-z]:[\\/]", text):
            raise NotesError("Paste the folder's full path on this PC, like D:\\Notes.")
        try:
            root = Path(text).resolve(strict=True)
        except (OSError, RuntimeError):
            raise NotesError("That folder was not found on this PC.") from None
        private = [Path(value).resolve() for value in (os.environ.get("ALFRED_DATA_DIR"), settings.BASE_DIR, settings.ALFRED_MEMORY_DIR, os.environ.get("SystemRoot"),
                   os.environ.get("ProgramFiles"), os.environ.get("ProgramData"), os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")) if value]
        if (not root.is_dir() or str(root).startswith("\\\\") or root.parent == root or root == Path.home().resolve()
                or any(_inside(root, place) or _inside(place, root) for place in private)):
            raise NotesError("Choose the notes folder itself, not a whole drive, your user folder, or a Windows or ALFRED folder.")
        chosen = str(root)
        if not _files(chosen):
            raise NotesError("There are no Markdown or text notes in that folder.")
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


def for_chat(user, query, *, limit=3):
    """The passages of the person's notes that hold most of what the question asks about; usually none."""
    path = folder(user)
    terms = set(_words(query)) - COMMON
    if not path or not terms or not Path(path).is_dir():
        return []
    passages = []
    for file, changed, size in _files(path):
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
    return [{"name": str(file.relative_to(path)), "excerpt": part} for _, file, part in kept[:limit]]
