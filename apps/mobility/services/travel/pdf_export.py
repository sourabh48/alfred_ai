"""Bounded private export of saved planning notes; no provider calls or private attachments."""
from html import escape
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile

from django.utils import timezone
from pypdf import PdfWriter
from pypdf.errors import PyPdfError
from rest_framework.exceptions import APIException, ValidationError

from alfred_ai.services.api_errors import safe_error_details
from alfred_ai.services.ocr_process import hidden_process_options
from alfred_private_storage import private_directory

from .google_keep import maps_link
from .presentation import age_saved_facts


class PDFUnavailable(APIException):
    status_code = 503
    default_detail = "The itinerary PDF could not be generated. Your saved trip is unchanged."


def _text(value, fallback="Not recorded"):
    if value is None or value == "":
        value = fallback
    if not isinstance(value, str) or len(value) > 2400:
        raise ValidationError({"detail": "Saved itinerary text exceeds the current PDF limits or is malformed. The saved trip is unchanged."})
    return escape(value)


PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>ALFRED private saved itinerary</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><style>
@page{size:A4;margin:42pt 42pt 54pt;@bottom-left{content:"ALFRED | Private itinerary | " counter(page) " / " counter(pages);font:8pt "Segoe UI",sans-serif}}
body{margin:0;font:11pt/1.35 "Segoe UI","Nirmala UI",sans-serif;color:#162a42;overflow-wrap:anywhere}h1{font-size:22pt}h2{font-size:15pt;color:#164e76;break-after:avoid}
p,li{margin-bottom:9pt}.notice{font-weight:bold;padding:6pt}.small{font-size:9pt}li{break-inside:avoid}</style></head><body>%s</body></html>"""


def _print(content):
    """The page as a PDF and its number of pages. Microsoft Edge, which every Windows PC has, draws it, so Hindi and other
    Indian scripts join their letters correctly. It runs hidden, with an empty profile of its own and no way to the internet."""
    from alfred_tray import _edge
    try:
        with tempfile.TemporaryDirectory(prefix="alfred-pdf-", ignore_cleanup_errors=True) as directory:
            root = private_directory(Path(directory))
            (root / "page.html").write_text(PAGE % content, encoding="utf-8")
            subprocess.run([str(_edge() or ""), "--headless=new", "--disable-gpu", f"--user-data-dir={root / 'profile'}", "--no-first-run",
                            "--disable-extensions", "--disable-sync", "--disable-component-update", "--disable-background-networking",
                            "--host-resolver-rules=MAP * ~NOTFOUND", "--no-pdf-header-footer", f"--print-to-pdf={root / 'page.pdf'}",
                            (root / "page.html").as_uri()],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=True,
                           **hidden_process_options())
            writer = PdfWriter(clone_from=BytesIO((root / "page.pdf").read_bytes()))
    except (OSError, ValueError, PyPdfError, subprocess.SubprocessError) as error:
        safe_error_details(error, PDFUnavailable.default_detail, logger_name=__name__)
        raise PDFUnavailable() from None
    writer.add_metadata({"/Author": "ALFRED", "/Creator": "ALFRED"})
    output = BytesIO()
    writer.write(output)
    return output.getvalue(), len(writer.pages)


def itinerary_pdf(plan):
    raw = plan.itinerary
    if not isinstance(raw, dict) or not isinstance(raw.get("days"), list) or not 1 <= len(raw["days"]) <= 60:
        raise ValidationError({"detail": "Choose a place and let ALFRED plan 1–60 days before downloading its PDF."})
    try:
        itinerary = age_saved_facts({"itinerary": raw})["itinerary"]
        route = itinerary.get("route", {})
        sections = [f'<h1>{_text(plan.title)}</h1>',
            '<p class="notice">PRIVATE SAVED ITINERARY — planning notes, not proof of a booking, route access or current availability. Recheck conditions before travel. Downloaded copies remain your responsibility.</p>',
            f'<p>Saved status: {_text(plan.get_status_display() if plan.pk else "Not saved in ALFRED yet")}<br>Destination: {_text(plan.destination)}<br>Dates: {plan.start_date.isoformat() if plan.start_date else "Not recorded"} to {plan.end_date.isoformat() if plan.end_date else "Not recorded"}<br>Travel mode: {_text(plan.get_transport_mode_display())}</p>',
            f'<p class="small">{f"Saved snapshot: {plan.updated_at.isoformat()}<br>" if plan.pk else ""}Exported: {timezone.now().isoformat()}</p>',
            '<p>Costs, private packing checklists, reminder records, linked documents and chat history are excluded.</p>',
            f'<h2>Route planning note</h2><p>{_text(route.get("summary"))}<br>Status: {_text(route.get("status"), "UNVERIFIED")} · confidence: {_text(route.get("confidence"), "UNKNOWN")}<br>{_text(route.get("note"), "No route verification is established by this export.")}</p>']
        for index, day in enumerate(itinerary["days"], 1):
            if not isinstance(day, dict) or not isinstance(day.get("items"), list) or len(day["items"]) > 30:
                raise ValueError()
            sections.append(f'<h2>Day {index}: {_text(day.get("title"))}</h2><p>{_text(day.get("date"), "Date not recorded")}</p><ul>')
            for item in day["items"]:
                if not isinstance(item, dict):
                    raise ValueError()
                link = f'<br>{_text(maps_link(item["place_id"], item.get("title") or "Place"))}' if item.get("name_hidden") else ''  # its name is on Google Maps
                sections.append(f'<li><strong>{_text(item.get("title"))}</strong><br>{_text(item.get("period"))} · {_text(item.get("duration"))}{link}</li>')
            sections.append('</ul>')
        sections.append('<h2>Retained source evidence</h2><p>These are saved source snapshots. Their dates and unknowns are retained; this export performs no live checks.</p><ul>')
        groups = [("Trip", itinerary.get("sources", []))]
        stops = itinerary.get("stops", [])
        if not isinstance(stops, list) or len(stops) > 5:
            raise ValueError()
        for stop in stops:
            if not isinstance(stop, dict):
                raise ValueError()
            groups.append((stop.get("name"), stop.get("sources", [])))
        if any(not isinstance(sources, list) for _, sources in groups) or sum(len(sources) for _, sources in groups) > 100:
            raise ValueError()
        source_count = 0
        for location, sources in groups:
            for source in sources:
                if not isinstance(source, dict):
                    raise ValueError()
                if source.get("data_type") not in ("route", "weather", "place", "places", "restriction", "restrictions", "permits"):
                    continue
                source_count += 1
                sections.append(f'<li><strong>{_text(location)}</strong>: {_text(source.get("source_name"))} · {_text(source.get("data_type"))}<br>Status: {_text(source.get("status"), "UNVERIFIED")} · confidence: {_text(source.get("confidence"), "UNKNOWN")} · freshness: {_text(source.get("freshness"), "UNKNOWN")}<br>Checked: {_text(source.get("retrieved_at"))} · expires: {_text(source.get("valid_until") or source.get("expires_at"))}</li>')
        if not source_count:
            sections.append('<li>No route, weather, place or restriction source metadata was retained.</li>')
        sections.append('</ul>')
        content = ''.join(sections)
        if len(content) > 180000:
            raise ValidationError({"detail": "This saved itinerary exceeds the current PDF size limit. It is unchanged."})
    except (KeyError, TypeError, AttributeError, ValueError):
        raise ValidationError({"detail": "The saved itinerary is malformed. Its data is retained; no partial PDF was exported."}) from None
    result, pages = _print(content)
    if pages > 40:
        raise ValidationError({"detail": "The saved itinerary exceeds the 40-page PDF limit. No partial PDF was exported."})
    if len(result) > 8*1024*1024:
        raise ValidationError({"detail": "The saved itinerary exceeds the current PDF output limit."})
    return result
