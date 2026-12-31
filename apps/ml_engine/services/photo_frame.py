"""Photo frame (ALFRED 3.0: L3-FRAME): the pictures the wall display shows while it rests.

Nothing is in the frame until the person ticks it: whole trips from Travel, and one folder of pictures on this PC. One picture
can be taken out again by itself. Each picture is redrawn smaller for the screen, without its camera or location data, and is
answered only to the signed-in person it belongs to. ALFRED only reads the folder. The choices live in their encrypted vault.
"""
from __future__ import annotations

import io
import os
import stat
from hashlib import sha256
from pathlib import Path

from alfred_ai.services.live_version import bump_data_version

from .chat_reminders import ReminderError
from .household import editing, load
from .notes_folder import NOT_HERE, NotesError, own_folder

KINDS = {".jpg", ".jpeg", ".png", ".webp"}
MOST, MOST_HIDDEN = 500, 2000
FILE_BYTES, PIXELS = 40 * 1024 * 1024, 120_000_000  # a phone's 108-megapixel photo still fits
WIDE, SMALL = 1920, 240


def _linked(path):
    return any(place.is_symlink() or place.is_junction() for place in (path, *path.parents))


def _files(folder):
    """{identity: path} of the pictures directly in the folder, newest first. Links, hidden files and files still in the cloud are skipped."""
    if not folder:
        return {}
    root, found = Path(folder), []
    try:
        if _linked(root):
            return {}
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.name.startswith(".") or os.path.splitext(entry.name)[1].lower() not in KINDS:
                    continue
                info = entry.stat(follow_symlinks=False)
                if (stat.S_ISREG(info.st_mode) and not info.st_file_attributes & (NOT_HERE | stat.FILE_ATTRIBUTE_HIDDEN)
                        and info.st_size <= FILE_BYTES):
                    found.append((-info.st_mtime_ns, entry.name))
    except OSError:  # the folder was moved, or its drive is not connected
        return {}
    # A name stands for the picture, so a hidden one that is renamed has to be hidden again.
    return {"f" + sha256(f"{root}|{name}".casefold().encode()).hexdigest()[:24]: root / name for _, name in sorted(found)[:MOST]}


def _albums(user):
    from apps.mobility.models import TripPhoto
    return TripPhoto.objects.filter(user=user, travel_plan__user=user).exclude(image="")


def _pictures(user, frame):
    """Every identity in a ticked trip or the folder, hidden ones too."""
    trips = _albums(user).filter(travel_plan_id__in=frame.get("trips", [])).order_by("-taken_at", "-id").values_list("pk", flat=True)[:MOST]
    return [f"t{key}" for key in trips] + list(_files(frame.get("folder")))


def shown(user):
    """What the frame may show now, read afresh each time so a hidden or deleted picture is gone at the next look."""
    frame = load(user)["frame"]
    hidden = set(frame.get("hidden", ()))
    return [key for key in _pictures(user, frame) if key not in hidden]


def picture(user, identity, small=False):
    """The redrawn JPEG, or None when it is not in the frame. `small` is Settings' own list, where a hidden picture still shows."""
    from PIL import Image, ImageOps
    frame = load(user)["frame"]
    if identity not in _pictures(user, frame) or (not small and identity in frame.get("hidden", ())):
        return None
    try:
        if identity.startswith("t"):
            source = _albums(user).get(pk=int(identity[1:])).image.open("rb")
        else:
            path = _files(frame["folder"])[identity]
            source = path.open("rb")
        size = SMALL if small else WIDE
        with source, Image.open(source, formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > PIXELS:
                return None
            image.draft("RGB", (size, size))
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((size, size))
            out = io.BytesIO()
            Image.frombytes("RGB", image.size, image.tobytes()).save(out, "JPEG", quality=85)  # a new picture: no camera or location data
    except Exception:  # deleted meanwhile, or not a picture at all
        return None
    return out.getvalue()


def page(user, today):
    from django.db.models import Count
    data = load(user)
    frame, hidden = data["frame"], set(data["frame"].get("hidden", ()))
    trips = _albums(user).values("travel_plan_id", "travel_plan__title").annotate(count=Count("pk")).order_by("travel_plan__title", "travel_plan_id")
    return {"revision": data["revision"], "folder": frame.get("folder", ""), "found": len(_files(frame.get("folder"))), "most": MOST,
            "trips": [{"id": row["travel_plan_id"], "title": row["travel_plan__title"], "count": row["count"], "on": row["travel_plan_id"] in frame.get("trips", [])} for row in trips],
            "pictures": [{"id": key, "hidden": key in hidden} for key in _pictures(user, frame)]}


def change(user, action, fields, revision):
    """One of: tick the trips, choose or forget the folder, take one picture out of the frame or put it back."""
    want = {"trips": {"trips"}, "folder": {"path"}, "hide": {"id"}, "show": {"id"}}.get(action)
    if not isinstance(fields, dict) or type(revision) is not int or want is None or set(fields) != want:
        raise ReminderError("Use the photo frame's own fields.")
    folder = ""
    if action == "folder":
        if not isinstance(fields["path"], str):
            raise ReminderError("Give the folder's path.")
        if fields["path"].strip():
            try:
                root = own_folder(fields["path"], "photos")
            except NotesError as error:
                raise ReminderError(str(error)) from None
            if _linked(Path(os.path.abspath(fields["path"].strip().strip('"')))):
                raise ReminderError("That folder is a link to another place. Choose the real folder.")
            folder = str(root)
            if not _files(folder):
                raise ReminderError("There are no JPEG, PNG or WebP pictures directly in that folder.")
    with editing(user, revision) as data:
        frame = data["frame"]
        if action == "trips":
            owned = set(_albums(user).values_list("travel_plan_id", flat=True))
            if not isinstance(fields["trips"], list) or not all(type(key) is int and key in owned for key in fields["trips"]):
                raise ReminderError("Choose from your own trips with photos.")
            frame["trips"] = sorted(set(fields["trips"]))
        elif action == "folder":
            frame["folder"] = folder
        else:
            hidden = [key for key in frame.get("hidden", []) if key != fields["id"]]
            if action == "hide":
                if fields["id"] not in _pictures(user, frame):
                    raise ReminderError("That picture is not in the frame any more.")
                if len(hidden) >= MOST_HIDDEN:
                    raise ReminderError(f"Up to {MOST_HIDDEN} pictures can be hidden. Take the trip or folder out of the frame instead.")
                hidden.append(fields["id"])
            frame["hidden"] = hidden
    bump_data_version(user.pk)  # an open wall display reads its list again now
