from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from alfred_ai.services.document_extraction import extract_document_text
from alfred_ai.services.public_http import PublicHTTPError
from alfred_ai.services.upload_limits import UploadLimitExceeded, parser_budget, read_upload_bytes

from ..services import bills, home_lists, household, household_import, kitchen, scam_check, voice_notes, before_trip, commute, life_events, price_watch, family_calendar, leave_now, outages, photo_frame, breach, consumer, publishing, recalls, schemes, card_rewards, tax_filing
from ..services.chat_reminders import ReminderError

UNAVAILABLE = {"detail": "Your private lists cannot be opened on this PC right now. Nothing was changed."}


@method_decorator(never_cache, name="dispatch")
class HouseholdAPI(APIView):
    """L3-WHERE/EXPIRY/IOU/SOS: GET the person's own household list; POST {action, revision, fields} makes one change.
    A part with its own page subclasses this and names its service, a module with page() and change()."""
    permission_classes = [IsAuthenticated]
    service = household

    def get(self, request):
        try:
            return Response(self.service.page(request.user, timezone.localdate()))
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        if set(data) != {"action", "revision", "fields"} or not isinstance(data["action"], str):
            return Response({"detail": "Use the household form's own fields."}, status=400)
        try:
            self.service.change(request.user, data["action"], data["fields"], data["revision"])
        except ReminderError as error:
            return Response({"detail": str(error)}, status=409 if isinstance(error, household.Stale) else 400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)
        return self.get(request)


@method_decorator(never_cache, name="dispatch")
class ThingsImportAPI(APIView):
    """L3-INV: what a CSV file of things holds, for the person to approve row by row. Nothing is saved here."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "Choose a CSV file."}, status=400)
        try:
            return Response(household_import.plan(request.user, upload.read(household_import.MAX_BYTES + 1)))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


class BillsAPI(HouseholdAPI):
    """L3-BILLS: the person's bills. Paying stays in their own UPI app."""
    service = bills


@method_decorator(never_cache, name="dispatch")
class BillCodeAPI(APIView):
    """The UPI code for one bill, drawn on this PC."""
    permission_classes = [IsAuthenticated]

    def get(self, request, identity):
        try:
            return Response({"svg": bills.code(request.user, identity)})
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


@method_decorator(never_cache, name="dispatch")
class BillReadAPI(APIView):
    """Fill the form from a bill's file or pasted text. Read on this PC by fixed rules; nothing is stored or sent."""
    permission_classes = [IsAuthenticated]
    TYPES = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".txt")

    @parser_budget
    def post(self, request):
        upload, text = request.FILES.get("file"), request.data.get("text") if isinstance(request.data, dict) else None
        try:
            if upload:
                if not upload.name.lower().endswith(self.TYPES):
                    raise ReminderError("Choose a PDF, a photo or a text file of the bill.")
                text = extract_document_text(read_upload_bytes(upload), upload.name).text
            return Response(bills.read(text, timezone.localdate()))
        except UploadLimitExceeded as error:  # too large, or too slow to read: each says so itself
            return Response({"detail": str(error.detail)}, status=400)
        except (ValueError, RuntimeError) as error:  # RuntimeError: the separate reader gave up on this file
            return Response({"detail": str(error) if isinstance(error, ReminderError) else "This file could not be read. Type the bill in instead."}, status=400)


@method_decorator(never_cache, name="dispatch")
class HomeListCodeAPI(APIView):
    """The UPI code for what one home-list entry still owes, drawn on this PC."""
    permission_classes = [IsAuthenticated]

    def get(self, request, key, identity):
        try:
            return Response(home_lists.code(request.user, key, identity))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


class CardRewardsAPI(HouseholdAPI):
    """L3-REWARDS: points and typed reward rules by card; with ?amount= and ?spend= what each card gives back on that purchase."""
    service = card_rewards

    def get(self, request):
        if "amount" not in request.query_params:
            return super().get(request)
        try:
            return Response(card_rewards.compare(request.user, request.query_params["amount"], request.query_params.get("spend"), timezone.localdate()))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


class OutagesAPI(HouseholdAPI):
    """L3-OUTAGE: planned power and water cuts, and the utilities' own pages."""
    service = outages


@method_decorator(never_cache, name="dispatch")
class OutageReadAPI(APIView):
    """Fill the form from a pasted notice. Read on this PC by fixed rules; nothing is stored or sent."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            return Response(outages.read(request.data.get("text") if isinstance(request.data, dict) else None, timezone.localdate()))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)


class TaxFilingAPI(HouseholdAPI):
    """L3-ITR: the AIS and Form 26AS beside the person's records, and the filing checklist. Filing stays on the portal."""
    service = tax_filing


@method_decorator(never_cache, name="dispatch")
class TaxStatementAPI(APIView):
    """Read one AIS or Form 26AS PDF on this PC. The lines are kept in the person's encrypted list; the file is not."""
    permission_classes = [IsAuthenticated]

    @parser_budget
    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None or not upload.name.lower().endswith(".pdf"):
            return Response({"detail": "Choose the PDF of your AIS or Form 26AS."}, status=400)
        try:
            text, today = extract_document_text(read_upload_bytes(upload), upload.name).text, timezone.localdate()
        except UploadLimitExceeded as error:
            return Response({"detail": str(error.detail)}, status=400)
        except (ValueError, RuntimeError):
            return Response({"detail": "This file could not be read. Nothing was kept."}, status=400)
        try:
            kept = tax_filing.keep(request.user, text, today)
            return Response({**tax_filing.page(request.user, today), "kept": kept})
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


class KitchenAPI(HouseholdAPI):
    """L3-PANTRY/CHEF: the pantry and recipes; GET ?recipe=&servings= gives one recipe's amounts for that many servings."""
    service = kitchen

    def get(self, request):
        if "recipe" not in request.query_params:
            return super().get(request)
        try:
            return Response(kitchen.plan(request.user, request.query_params["recipe"], request.query_params.get("servings", ""), timezone.localdate()))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


class ShoppingAPI(HouseholdAPI):
    """L3-SHOP: things the person thinks of buying and the prices they recorded. Nothing is looked up online."""
    service = price_watch


class CommuteAPI(HouseholdAPI):
    """L3-COMMUTE: what a regular trip costs in a month."""
    service = commute


@method_decorator(never_cache, name="dispatch")
class CommuteTransitAPI(APIView):
    """One look at public transport for a saved trip. The two addresses go to Google and are not kept, nor is its answer."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        try:
            return Response(commute.transit(request.user, data.get("id"), data.get("origin"), data.get("destination"), timezone.localdate()))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


class LifeEventsAPI(HouseholdAPI):
    """L3-LIFE: events the person made themselves."""
    service = life_events


@method_decorator(never_cache, name="dispatch")
class BeforeTripAPI(APIView):
    """L3-LIFE: what to do at home before one of the person's own trips."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from apps.mobility.models import TravelPlan
        plan = TravelPlan.objects.filter(user=request.user, pk=pk).first()
        if plan is None:
            return Response({"detail": "Trip not found."}, status=404)
        try:
            return Response(before_trip.page(request.user, plan, timezone.localdate()))
        except (RuntimeError, OSError):
            return Response({"detail": "Your private lists cannot be opened on this PC right now."}, status=503)


class VoiceNotesAPI(HouseholdAPI):
    """L3-VNOTE: the person's own notes. The recording never comes here, only the text they saved."""
    service = voice_notes


class FamilyCalendarAPI(HouseholdAPI):
    """L3-FAMCAL: the week ahead of this person and the accounts linked to theirs, and which calendars they show."""
    service = family_calendar


class LeaveAPI(HouseholdAPI):
    """L3-LEAVE: when to leave for events that have a place, where from, and which events to leave out."""
    service = leave_now


class PhotoFrameAPI(HouseholdAPI):
    """L3-FRAME: which pictures may be in the wall display's photo frame. A folder is chosen on the PC that holds it."""
    service = photo_frame

    def post(self, request):
        from alfred_ai.services.native_web import is_this_pc
        if isinstance(request.data, dict) and request.data.get("action") == "folder" and not is_this_pc(request.META.get("REMOTE_ADDR", "")):
            return Response({"detail": "Choose the photos folder on the PC that runs ALFRED."}, status=403)
        return super().post(request)


class ComplaintsAPI(HouseholdAPI):
    """L3-LAW: consumer complaints in India. ALFRED files and sends nothing."""
    service = consumer


class PublishingAPI(HouseholdAPI):
    """L3-PUBLISH: planned articles and drafts; GET ?text=<id> gives the finished text to copy. Nothing is published."""
    service = publishing

    def get(self, request):
        if "text" not in request.query_params:
            return super().get(request)
        try:
            return Response(publishing.finished(request.user, request.query_params["text"]))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


@method_decorator(never_cache, name="dispatch")
class ScamCheckAPI(APIView):
    """L3-SCAM: the warning signs in pasted text. Read on this PC; not saved, logged or sent."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        text = request.data.get("text") if isinstance(request.data, dict) and set(request.data) == {"text"} else None
        try:
            return Response(scam_check.check(text))
        except ValueError as error:
            return Response({"detail": str(error)}, status=400)


@method_decorator(never_cache, name="dispatch")
class RecallAPI(APIView):
    """L3-SAFE: US recall notices for one thing. Only its brand is sent, and only on this press."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        thing = request.data.get("thing") if isinstance(request.data, dict) and set(request.data) == {"thing"} else None
        try:
            return Response(recalls.check(request.user, thing, timezone.localdate()))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(UNAVAILABLE, status=503)


@method_decorator(never_cache, name="dispatch")
class BreachAPI(APIView):
    """L3-BREACH: known hash endings for five characters. The password itself stays in the browser."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        prefix = request.data.get("prefix") if isinstance(request.data, dict) and set(request.data) == {"prefix"} else None
        try:
            return Response({"endings": breach.endings(prefix)})
        except (ValueError, PublicHTTPError):
            return Response({"detail": "The check did not work, so nothing is known about this password. Try again later."}, status=400)


@method_decorator(never_cache, name="dispatch")
class SchemesAPI(APIView):
    """L3-SCHEME: which schemes the answers may fit. The answers are not saved or sent."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            return Response(schemes.check(request.data, timezone.localdate()))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
