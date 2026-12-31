from django.db import DatabaseError
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..services import standing_permissions, task_bots
from ..services.assistant_actions import ActionConflict, ActionError, cancel, confirm, prepare


def _failure(error):
    if isinstance(error, DatabaseError):
        return Response({"detail": "Confirmation could not be verified. Retry this same review safely or check Budgets."}, status=503)
    return Response({"detail": str(error)}, status=409 if isinstance(error, ActionConflict) else 400)


@method_decorator(never_cache, name="dispatch")
class AssistantActionProposeAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not isinstance(request.data, dict) or set(request.data) - {"text"}:
            return Response({"detail": "Supply only the action request text."}, status=400)
        from ..services import everyday
        try:
            if done := everyday.run(request.user, request.data.get("text")):  # alarms, timers and lists: done at once
                return Response({"proposal": None, "done": {"message": done, "url": everyday.URL, "link_text": "See your alarms and lists"}})
            proposal = prepare(request.user, request.data.get("text"), timezone.localdate())
            if proposal and (done := standing_permissions.run(request.user, proposal)):  # ASSIST2-029
                return Response({"proposal": None, "done": {**{key: done[key] for key in ("message", "url", "link_text")}, "remembered": True}})
            if proposal and standing_permissions.key(proposal["action"], proposal["fields"]):
                proposal["can_remember"] = True
            return Response({"proposal": proposal})
        except (ActionError, everyday.ReminderError) as error:
            return Response({"proposal": None, "detail": str(error)})
        except DatabaseError as error:
            return _failure(error)
        except (RuntimeError, OSError):  # said here, or the model would answer "wake me at 6" as if it were done
            return Response({"detail": everyday.LOCKED}, status=503)


@method_decorator(never_cache, name="dispatch")
class AssistantActionConfirmAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not isinstance(request.data, dict) or set(request.data) - {"proposal_id", "action", "fields", "confirmed", "summary", "expires_at", "revision", "depends_on", "can_remember", "remember"}:
            return Response({"detail": "Use the reviewed proposal fields."}, status=400)
        if request.data.get("confirmed") is not True:
            return Response({"detail": "Confirm the action first."}, status=400)
        try:
            result = confirm(request.user, request.data.get("proposal_id"), request.data.get("action"), request.data.get("fields"))
            if request.data.get("remember") is True:
                standing_permissions.remember(request.user, request.data["action"], request.data["fields"], result["message"])
            return Response(result, status=200 if result["already_applied"] else 201)
        except (ActionError, DatabaseError) as error:
            return _failure(error)
        except (RuntimeError, OSError):  # nothing was saved, so the same card can be confirmed again
            from ..services.everyday import LOCKED
            return Response({"detail": LOCKED}, status=503)


@method_decorator(never_cache, name="dispatch")
class TaskBotsAPI(APIView):
    """GET lists the bots and pending proposals; POST runs, confirms or dismisses one (owner's own only)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({"bots": task_bots.catalog(), "proposals": task_bots.pending(request.user)})

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        operation = data.get("operation")
        shapes = {"run": {"operation", "bot"}, "dismiss": {"operation", "proposal_id"}, "later": {"operation", "proposal_id"},
                  "confirm": {"operation", "proposal_id", "item_ids", "fingerprint", "confirmed"}}
        if operation not in shapes or set(data) != shapes[operation]:
            return Response({"detail": "Choose run, confirm, later or dismiss with only its fields."}, status=400)
        try:
            if operation == "run":
                return Response({"proposal": task_bots.run(request.user, data["bot"], timezone.localdate())})
            if operation == "dismiss":
                return Response(task_bots.dismiss(request.user, data["proposal_id"]))
            if operation == "later":
                return Response(task_bots.later(request.user, data["proposal_id"]))
            if data["confirmed"] is not True:
                return Response({"detail": "Confirm the reviewed items first."}, status=400)
            return Response(task_bots.confirm(request.user, data["proposal_id"], data["item_ids"], data["fingerprint"], timezone.localdate()))
        except (ActionError, DatabaseError) as error:
            return _failure(error)


@method_decorator(never_cache, name="dispatch")
class AssistantActionCancelAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not isinstance(request.data, dict) or set(request.data) != {"proposal_id"}:
            return Response({"detail": "Choose a proposal to cancel."}, status=400)
        try:
            return Response(cancel(request.user, request.data["proposal_id"]))
        except (ActionError, DatabaseError) as error:
            return _failure(error)


@method_decorator(never_cache, name="dispatch")
class AssistantRulesAPI(APIView):
    """ASSIST2-029/030: GET lists remembered approvals and what ALFRED did; POST {forget: key} takes one approval back."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from ..services.activity_log import review
        return Response({"remembered": standing_permissions.listing(request.user), "log": review(request.user)})

    def post(self, request):
        name = request.data.get("forget") if isinstance(request.data, dict) and set(request.data) == {"forget"} else None
        if not isinstance(name, str):
            return Response({"detail": "Choose which approval to take back."}, status=400)
        standing_permissions.forget(request.user, name)
        return self.get(request)


@method_decorator(never_cache, name="dispatch")
class NotesFolderAPI(APIView):
    """ASSIST2-032: GET says which notes folder ALFRED reads; PUT {path} chooses one, or none with an empty path."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from ..services.notes_folder import status
        return Response(status(request.user))

    def put(self, request):
        from alfred_ai.services.native_web import is_this_pc
        from ..services.notes_folder import NotesError, choose
        if not is_this_pc(request.META.get("REMOTE_ADDR", "")):
            return Response({"detail": "Choose the notes folder on the PC that runs ALFRED."}, status=403)
        if not isinstance(request.data, dict) or set(request.data) != {"path"} or not isinstance(request.data["path"], str):
            return Response({"detail": "Give the folder's path."}, status=400)
        try:
            return Response(choose(request.user, request.data["path"]))
        except NotesError as error:
            return Response({"detail": str(error)}, status=400)


@method_decorator(never_cache, name="dispatch")
class ChatRemindersAPI(APIView):
    """ASSIST2-010: GET lists the owner's chat reminders and watches; POST removes one, or pauses a standing question."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from ..services.chat_reminders import listing
        return Response(listing(request.user))

    def post(self, request):
        from ..services.chat_reminders import ReminderError, remove
        data = request.data if isinstance(request.data, dict) else {}
        if set(data) != {"action", "id", "revision"} or data["action"] not in ("remove", "pause", "resume"):
            return Response({"detail": "Choose a reminder to remove."}, status=400)
        try:
            if data["action"] != "remove":
                from ..services.standing_questions import set_paused
                return Response(set_paused(request.user, data["id"], data["revision"], data["action"] == "pause"))
            return Response(remove(request.user, data["id"], data["revision"]))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=409 if "changed" in str(error) else 400)


@method_decorator(never_cache, name="dispatch")
class AlarmAPI(APIView):
    """ASSIST2-025: what is ringing for this person and when the next alarm is due; POST stops or snoozes what rings."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from ..services import alarm_clock
        from ..services.everyday import describe
        words = request.query_params.get("names") != "hide"  # the wall display: guests can read it
        items = [dict(zip(("name", "when"), describe(row, words=words)), id=row["id"], kind=row["kind"]) for row in alarm_clock.ringing(request.user)]
        return Response({"ringing": items, "next": alarm_clock.next_due(request.user)})

    def post(self, request):
        from ..services import alarm_clock
        from ..services.everyday import SNOOZE
        action = request.data.get("action") if isinstance(request.data, dict) and set(request.data) == {"action"} else None
        if action not in ("stop", "snooze"):
            return Response({"detail": "Choose stop or snooze."}, status=400)
        alarm_clock.stop(request.user) if action == "stop" else alarm_clock.snooze(request.user, SNOOZE)
        return self.get(request)
