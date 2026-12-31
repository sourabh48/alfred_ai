"""APP2-011: documents in your pocket. "Show my bike insurance" in the phone chat finds the person's own bike document
(insurance, PUC, RC, licence or roadside cover) on the PC and shows it view-only after a passkey in the last 5 minutes.

- The PC sends page images only (a PDF is drawn to JPEG pages here), never the file, with no-store; the phone shows them
  in the page, offers no download, keeps nothing and clears them when the app locks.
- Every view is audited by the phone API and alerts the person's other devices (security push and Telegram).
"""
from __future__ import annotations

import base64
import io
import re

from .mobile_devices import MobileError

ASK = re.compile(r"^(?:please\s+)?(?:show|open|find|get|pull up)\s+(?:me\s+)?(?:my\s+)?(?P<what>[a-z][a-z .'-]{1,59}?)\s*[.!?]?$", re.I)
KINDS = (("insurance", re.compile(r"\binsurance\b|\bpolicy\b", re.I)), ("puc", re.compile(r"\bpuc\b|\bpollution\b", re.I)),
         ("registration", re.compile(r"\brc\b|\bregistration\b", re.I)), ("license", re.compile(r"\blicen[cs]e\b|\bdl\b", re.I)),
         ("roadside", re.compile(r"\broadside\b|\brsa\b", re.I)))
MAX_FILE, MAX_PAGES, DPI = 15 * 1024 * 1024, 5, 130


def _label(document) -> str:
    vehicle = f" ({document.vehicle_number})" if document.vehicle_number else ""
    return f"{document.bike_name}{vehicle}: {document.get_document_type_display()}"


def find(user, query: str):
    """{"document": …} for a matching saved document, {"answer": …} when none is saved, or None for any other question."""
    from apps.mobility.models import BikeDocument
    match = ASK.match(" ".join(str(query or "").split()))
    kind = next((name for name, pattern in KINDS if match and pattern.search(match.group("what"))), None)
    if kind is None:
        return None
    documents = list(BikeDocument.objects.filter(user=user, document_type=kind).exclude(document_file="").order_by("-expiry_date", "-id")[:10])
    words = set(re.findall(r"[a-z0-9]{3,}", match.group("what").lower())) - {"bike", "insurance", "policy", "pollution", "registration",
                                                                                "licence", "license", "roadside", "puc", "the"}
    named = [doc for doc in documents if words & set(re.findall(r"[a-z0-9]{3,}", f"{doc.bike_name} {doc.vehicle_number}".lower()))]
    if not documents:
        label = dict(BikeDocument.DOCUMENT_TYPE_CHOICES)[kind]
        return {"answer": f"No {label} document with a file is saved. Add it on your PC under Travel, Bike documents.",
                "provider": "local_evidence", "sources": []}
    document = (named or documents)[0]
    expires = f"expires {document.expiry_date:%d %b %Y}" if document.expiry_date else "no expiry date recorded"
    return {"document": {"id": document.pk, "title": _label(document), "detail": expires,
                         "others": len(documents) - 1}}


def _pages(data: bytes, name: str) -> list[dict]:
    from .upload_limits import limit
    room = limit("ALFRED_UPLOAD_IMAGE_PIXELS")
    if data[:5] == b"%PDF-":
        from .pdf_reader import Pdf
        pages = []
        try:
            with Pdf(data) as pdf:
                for index in range(min(len(pdf), MAX_PAGES)):
                    width, height = pdf.size(index)
                    if width * height * (DPI / 72) ** 2 > room:
                        raise ValueError("page too large to draw")
                    out = io.BytesIO()
                    pdf.image(index, DPI / 72).save(out, "JPEG", quality=90)
                    pages.append(out.getvalue())
        except Exception:
            raise MobileError("This document could not be drawn. Open it on your PC.", 422) from None
        return [{"type": "image/jpeg", "data": base64.b64encode(page).decode("ascii")} for page in pages]
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > room:
                raise ValueError("photo too large to draw")
            image = image.convert("RGB")
            image.thumbnail((1600, 1600))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=85)  # redrawn: no camera or location data reaches the phone
    except Exception:
        raise MobileError("This document could not be drawn. Open it on your PC.", 422) from None
    return [{"type": "image/jpeg", "data": base64.b64encode(out.getvalue()).decode("ascii")}]


def view(user, device, data) -> dict:
    """The pages of one of the person's own documents; the caller requires a fresh passkey and audits the view."""
    from apps.mobility.models import BikeDocument
    from .mobile_devices import alert
    if set(data) != {"id"} or type(data.get("id")) is not int:
        raise MobileError("Choose a document.", 400)
    document = BikeDocument.objects.filter(user=user, pk=data["id"]).exclude(document_file="").first()
    if document is None:
        raise MobileError("That document is not available.", 404)
    if document.document_file.size > MAX_FILE:
        raise MobileError("This document is too large to show on the phone. Open it on your PC.", 413)
    with document.document_file.open("rb") as handle:
        pages = _pages(handle.read(), document.document_file.name)
    alert(user, f"{device.get('name') or 'A phone'} viewed {_label(document)} through ALFRED Link.")
    return {"title": _label(document), "pages": pages, "note": "View only. Nothing is kept on this phone; it clears when the app locks."}
