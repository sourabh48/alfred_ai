"""Travel intent extraction with explicit provenance: word rules, plus the local model's reading of each message.

No private conversation, history, vehicle record or media is sent to a cloud model provider; the reading model runs on
this PC (travel/understanding.py). Unrecognised edits ask for clarification instead of inventing changes.
"""
import calendar
from copy import deepcopy
from datetime import date, timedelta
import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.expenses.money import money_float
from apps.mobility.models import BikeProfile, TravelMessage, TravelPlan, TravelPlanningSession
from .travel_catalog import CITIES, DESTINATIONS
from .travel_discovery import budget_for, candidates_for, fact, learn, profile_for, value
from .travel_itinerary import build_itinerary, build_multi_stop_itinerary, edit_itinerary, without_itinerary_commands
from .travel_research import queue_research
from .travel.answers import NOT_FOUND
from .travel.understanding import AMOUNT, BUDGET_LEADS, CITY_CODES, PAID_LEADS, PER_PERSON, rupees_in, stay_booked

STYLE_WORDS = {
    "mountains": ["mountain", "hills"], "beaches": ["beach"], "forests": ["forest", "nature"],
    "waterfalls": ["waterfall"], "wildlife": ["wildlife"], "historical places": ["history", "historical"],
    "architecture": ["architecture"], "trekking": ["trek", "hiking"], "camping": ["camping", "camp"],
    "photography": ["photography", "photos"], "food": ["food"], "culture": ["culture"], "nightlife": ["nightlife"],
    "quiet locations": ["peaceful", "quiet", "relaxing", "romantic"], "offbeat places": ["offbeat"],
    "adventure": ["adventure"], "slow travel": ["slow travel", "relaxed"], "cool weather": ["cool", "cooler"],
    "scenic roads": ["scenic", "bike trip", "road trip"], "budget travel": ["budget travel"],
}
MONTHS = {name.lower(): n for n in range(1, 13) for name in (calendar.month_name[n], calendar.month_abbr[n])}
MONTH_PATTERN = "|".join(sorted(MONTHS, key=len, reverse=True))
COUNT_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
GROUP_WORDS = {"duo": 2, "pair": 2, "trio": 3, "quartet": 4}


def say(session, text, chips=()):
    return TravelMessage.objects.create(session=session, role="assistant", text=text, chips=list(chips))


def trip_budget(state):
    """The whole trip's budget: a per-person one counts each traveller."""
    return (value(state, "budget") or 0) * (value(state, "number_of_travelers", 1) if value(state, "budget_scope") == "per_person" else 1)


def new_session(user, plan=None):
    session = TravelPlanningSession.objects.create(user=user, plan=plan, title=plan.title if plan else "Your next escape",status="draft")
    if plan:
        session.state = deepcopy(plan.planning_state)
        from .travel.packing import PRIVATE_PLAN_KEYS
        for key in PRIVATE_PLAN_KEYS:
            session.state.pop(key, None)
        for key, val in {"selected_destination": plan.destination, "available_start_date": plan.start_date.isoformat() if plan.start_date else None,
                         "available_end_date": plan.end_date.isoformat() if plan.end_date else None,
                         "transport_mode": plan.transport_mode, "trip_duration": plan.duration_days or None}.items():
            if val is not None:
                session.state[key] = fact(val, "saved_plan", True)
        if money_float(plan.budget) not in (value(session.state, "budget"), trip_budget(session.state)):  # else the per-person figure it was saved from stays
            session.state.update(budget=fact(money_float(plan.budget), "saved_plan", True), budget_scope=fact("whole_trip", "saved_plan", True))
        session.itinerary = plan.itinerary
        session.status = "ready" if plan.itinerary else "draft"
    from .travel.intent import PROFILE_KEYS, validate_preference
    profile = profile_for(user)
    aliases = {"typical_duration":"trip_duration", "preferred_transport":"transport_mode"}
    for key, pref in profile.preferences.items():
        target = aliases.get(key, key)
        if pref.get("source") == "user_removed" or target == "pillion":
            # Past companions do not establish occupancy for a new trip.
            continue
        if (target in PROFILE_KEYS or target == "trip_duration") and target not in session.state:
            try:
                validate_preference(target,pref.get("value"))
            except ValidationError:
                session.state["preference_review_needed"] = fact(True,"invalid_saved_preference",False)
                continue
            session.state[target] = fact(pref.get("value"), "saved_travel_preference", pref.get("confirmed_by_user",False), pref.get("confidence",.5))
    if not value(session.state, "origin") and user.city:
        session.state["origin"] = fact(user.city, "configured_home_city", False, .85)
    session.save()
    say(session, "Where are you thinking of going? Or just tell me your dates, budget, or the kind of escape you want. A destination is optional.",
        ["3-day bike trip", "Under ₹10,000", "Somewhere cool", "Weekend escape", "Photography trip", "Surprise me"])
    return session


def extract(state, text, reading=None):
    prior_mode = deepcopy(state.get("transport_mode"))
    incoming = deepcopy(state)
    state = deepcopy(state)
    lower = text.lower().strip().replace("’", "'")
    notes = []
    def put(k, v, source="user_message", confirmed=True, confidence=1):
        state[k] = fact(v, source, confirmed, confidence)
    booked = stay_booked(lower)
    paid = rupees_in(lower, PAID_LEADS) if booked else None
    rest = lower[:paid[1][0]] + " " * (paid[1][1]-paid[1][0]) + lower[paid[1][1]:] if paid else lower  # "for around 8000" is said once
    money = rupees_in(rest, BUDGET_LEADS) or rupees_in(rest, (rf"^{AMOUNT}(?=\s*/-$)",))
    if booked:
        put("stay_booked", True)
        budget_said = re.search(r"\b(?:budget|under|around)\b", rest)
        paid = paid or (None if budget_said else money)
        if paid:
            amount = float(paid[0])
            if not 0 < amount <= 100000000:
                raise ValidationError("Choose a positive amount up to \u20b910 crore.")
            put("booked_stay_cost", amount)
            notes.append(f"Noted: your stay is already booked for \u20b9{amount:,.0f}. I'll count it as paid, not as your trip budget.")
        else:
            notes.append("Noted: your stay is already booked. Tell me what it cost and I'll count it as paid.")
        if not budget_said:
            money = None
            reading = {k: v for k, v in (reading or {}).items() if k not in ("budget", "budget_scope")}
    if money:
        amount = float(money[0])
        if not 0 < amount <= 100000000:
            raise ValidationError("Choose a positive budget up to ₹10 crore.")
        put("budget", amount)
        if money[2]:
            notes.append(f"I used the top of your range, ₹{amount:,.0f}, as the budget.")
        per_person = bool(PER_PERSON.search(lower))
        explicit_scope = per_person or bool(re.search(r"\btotal\b", lower))
        put("budget_scope", "per_person" if per_person else "whole_trip",
            "user_message" if explicit_scope else "planning_assumption", explicit_scope, 1 if explicit_scope else .7)
    for tier in ("budget", "moderate", "premium"):
        if lower in {tier, f"{tier} options"}:
            put("budget_type", tier)
    duration = re.search(r"\b(\d+)\s*[- ]?\s*days?\b", lower)
    if duration and not re.search(r"\bday\s*\d+", lower):
        if not 1 <= int(duration[1]) <= 30:
            raise ValidationError("Plan between 1 and 30 days per session.")
        put("trip_duration", int(duration[1]))
    elif "weekend" in lower and not value(state, "trip_duration"):
        put("trip_duration", 3 if "long" in lower else 2, "approximate_user_duration", False, .8)
    iso = re.findall(r"\b20\d{2}-\d{2}-\d{2}\b", lower)
    dates = None
    inferred_year = False
    try:
        if len(iso) >= 2:
            dates = (date.fromisoformat(iso[0]), date.fromisoformat(iso[1]))
        else:
            pattern = rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*({MONTH_PATTERN})?(?:,?\s+(20\d{{2}}))?\s*(?:to|until|till|through|[-–—])\s*(\d{{1,2}})(?:st|nd|rd|th)?\s*({MONTH_PATTERN})(?:,?\s+(20\d{{2}}))?"
            m = re.search(pattern, lower)
            if not m:  # month first: "dec 20 to 25", "dec from 20 to 25", "dec 30 to jan 2"
                first = re.search(rf"\b({MONTH_PATTERN})\.?\s+(?:from\s+)?(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(20\d{{2}}))?\s*(?:to|until|till|through|[-–—])\s*"
                                  rf"(?:({MONTH_PATTERN})\.?\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(20\d{{2}}))?", lower)
                if first:  # same groups as the day-first pattern: start day, start month, start year, end day, end month, end year
                    m = (None, first[2], first[1], first[3], first[5], first[4] or first[1], first[6])
            if m:
                over_new_year = MONTHS[m[5]] < MONTHS[m[2] or m[5]]
                # A year written last is the end's: "30 Dec to 2 Jan 2027" starts in 2026.
                year = int(m[3] or (int(m[6]) - over_new_year if m[6] else timezone.localdate().year))
                start = date(year, MONTHS[m[2] or m[5]], int(m[1]))
                end = date(int(m[6] or year + over_new_year), MONTHS[m[5]], int(m[4]))
                stated = m[3] or m[6]
                if not stated and end < timezone.localdate():
                    start, end = start.replace(year=start.year+1), end.replace(year=end.year+1)
                dates = start, end
                if not stated:
                    inferred_year = True
                    notes.append(f"I used {start.year} for these dates; tell me if you meant another year.")
            elif value(state, "trip_duration"):
                # "a 4 day trip starting 12 December": one start date and a known length
                one = re.findall(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_PATTERN})\b\.?(?:,?\s+(20\d{{2}}))?", lower)
                if len(one) == 1:
                    day, month, year = one[0]
                    start = date(int(year or timezone.localdate().year), MONTHS[month], int(day))
                    if not year and start < timezone.localdate():
                        start = start.replace(year=start.year+1)
                    dates = start, start + timedelta(days=int(value(state, "trip_duration"))-1)
                    if not year:
                        inferred_year = True
                        notes.append(f"I used {start.year} for these dates; tell me if you meant another year.")
        if dates:
            days = (dates[1]-dates[0]).days+1
            if not 1 <= days <= 30:
                raise ValueError()
            put("available_start_date", dates[0].isoformat(), "user_dates_inferred_year" if inferred_year else "user_message", not inferred_year, .85 if inferred_year else 1)
            put("available_end_date", dates[1].isoformat(), "user_dates_inferred_year" if inferred_year else "user_message", not inferred_year, .85 if inferred_year else 1)
            put("trip_duration", days)
    except ValueError:
        raise ValidationError("Use a valid date window of 1–30 days, for example ‘2 October to 5 October 2026’.")
    if "add one day" in lower or "add a day" in lower:
        put("trip_duration", min(30, int(value(state, "trip_duration", 2))+1))
    origin_match = re.search(r"(?:starting (?:from|in)|start (?:from|in)|origin(?: is)?|from)\s+([a-z][a-z .'-]{1,70}?)(?=[,.;!?]|\s+(?:for|on|with|under|and|to|home|by|via|in|next|this|today|tomorrow|tonight|starting|during|after|before)\b|$)", lower)
    if origin_match and not re.match(MONTH_PATTERN + r"|(?:next|this|today|tomorrow|tonight)\b", origin_match[1]):
        put("origin", CITY_CODES.get(origin_match[1].strip(), origin_match[1].strip().title()))  # "from blr" is Bengaluru
    elif (lower in CITIES and (not value(state, "origin") or value(state, "pending_question") == "origin")) or (value(state, "pending_question") == "origin" and re.fullmatch(r"[a-z][a-z .'-]{1,70}", lower)
                              and lower not in {"surprise me", "change starting city"}):
        put("origin", CITY_CODES.get(lower.strip(), lower.title()))
    if lower in {"yes", "yes use that", "confirm starting city"} or lower.startswith("confirm "):
        if value(state, "origin"):
            state["origin"] = fact(value(state, "origin"), "user_confirmation", True)
    if "change starting city" in lower:
        state.pop("origin", None)
    styles = set(value(state, "preferred_trip_style", []))
    avoided = set(value(state, "must_avoid", []))
    for style, words in STYLE_WORDS.items():
        for word in words:
            if re.search(r"\b"+re.escape(word), lower):
                if re.search(r"(?:no|not|avoid|without|remove|don't want)\s+(?:\w+\s+)?"+re.escape(word), lower):
                    avoided.add(style)
                    styles.discard(style)
                else:
                    styles.add(style)
                break
    for place in [d["name"] for d in DESTINATIONS] + ["Goa"]:
        if re.search(r"(?:not|avoid|except|no)\s+"+place.lower(), lower):
            avoided.add(place)
    if styles:
        put("preferred_trip_style", sorted(styles))
    if avoided:
        put("must_avoid", sorted(avoided))
    if any(w in lower for w in ("haven't visited", "not visited", "somewhere new", "mostly new")):
        put("novelty", "mostly_new")
    elif "familiar" in lower or "revisit" in lower:
        put("novelty", "mostly_familiar")
    for pattern, mode in [(r"\b(?:bike|motorcycle|riding)\b", "ride"), (r"\b(?:car|road trip)\b", "roadtrip"), (r"\btrain\b", "train"), (r"\bbus\b", "bus"), (r"\bflight|fly\b", "flight")]:
        if re.search(pattern, lower):
            put("transport_mode", mode)
    if "pillion" in lower:
        asking = "?" in lower or lower.startswith("can i")
        put("pillion", not bool(re.search(r"(?:no|without)\s+pillion", lower)), confirmed=not asking, confidence=.7 if asking else 1)
        if not asking and value(state, "pillion"):
            put("number_of_travelers", max(2, value(state, "number_of_travelers", 1)))
    for kind in ("solo", "couple", "family", "group"):
        if kind == "couple" and re.search(r"\bcouple of\b", lower):
            continue  # "a couple of days" says how long, not how many people
        if kind in lower or kind == "couple" and "romantic" in lower:
            put(kind+"_trip", True)
            if kind in {"solo", "couple"}:
                put("number_of_travelers", 1 if kind == "solo" else 2)
    counted = rf"(\d+|{'|'.join(COUNT_WORDS)})"
    travellers = re.search(counted + r"\s*(?:people|persons|travellers|travelers|adults|of us)\b", lower)
    friends = re.search(r"\bwith\s+(?:my\s+)?" + counted + r"\s+(?:friends|others)\b", lower)
    group = re.search(rf"\b({'|'.join(GROUP_WORDS)})\b", lower)
    count = (int(COUNT_WORDS.get(travellers[1], travellers[1])) if travellers
             else int(COUNT_WORDS.get(friends[1], friends[1])) + 1 if friends
             else GROUP_WORDS[group[1]] if group else None)
    if count is not None:
        if not 1 <= count <= 50:
            raise ValidationError("Use between 1 and 50 travellers.")
        put("number_of_travelers", count)
    if "not too much riding" in lower or "short rides" in lower:
        put("maximum_daily_driving", 200)
    daily = re.search(r"(\d+)\s*km\s*(?:a|per|each)?\s*day", lower)
    if daily:
        put("maximum_daily_driving", max(20, min(1000, int(daily[1]))))
    if "wake" in lower and "8" in lower:
        put("earliest_departure_hour", 8)
    for food in ("vegetarian", "vegan", "halal", "gluten-free"):
        if food in lower:
            put("food_preferences", food)
    for stay in ("homestay", "resort", "hostel", "hotel", "camping"):
        if stay in lower:
            put("preferred_accommodation", stay)
    for interest in ("camping", "trekking", "photography", "nightlife"):
        if interest in styles or interest in avoided:
            put(interest+"_interest", interest in styles)
    from .travel.intent import augment
    state = augment(state, text)
    understood = []
    for key, found in (reading or {}).items():  # the local model fills only what the rules did not read from this message
        if key in ("preferred_trip_style", "must_avoid"):  # lists add up with what the rules found
            found = sorted(set(value(state, key, [])) | set(found))
            if found == sorted(value(state, key, [])):
                continue
        elif state.get(key) != incoming.get(key) or (key == "transport_mode" and value(state, "compare_modes")):
            continue
        put(key, found, "local_ai_reading", True, .8)
        understood.append(key)
    if not dates and value(state, "trip_duration") != value(incoming, "trip_duration") and value(state, "available_start_date"):
        # A new length moves the last day; it stays as sure, or as unsure, as the first day is.
        end = date.fromisoformat(value(state, "available_start_date"))+timedelta(days=int(value(state, "trip_duration"))-1)
        state["available_end_date"] = {**state["available_start_date"], "value": end.isoformat()}
    if understood:
        notes.append("I understood: " + "; ".join(describe(key, value(state, key)) for key in understood) + ". Tell me if any of that is wrong.")
    if value(state,"compare_modes") and re.search(r"\b(?:compare|vs|versus)\b",lower):
        if prior_mode:
            state["transport_mode"] = prior_mode
        else:
            state.pop("transport_mode",None)
    return state, notes


LABELS = {"requested_destination": "going to {}", "origin": "starting from {}", "available_start_date": "from {}",
          "available_end_date": "to {}", "trip_duration": "{} days", "budget": "budget ₹{:,.0f}", "booked_stay_cost": "stay already booked for ₹{:,.0f}", "budget_scope": "budget is {}",
          "number_of_travelers": "{} travellers", "transport_mode": "travelling by {}", "preferred_trip_style": "you like {}",
          "must_avoid": "avoid {}", "food_preferences": "{} food", "preferred_accommodation": "stay in a {}"}
MODE_WORDS = {"ride": "motorbike", "roadtrip": "car", "train": "train", "bus": "bus", "flight": "flight"}


def describe(key, found):
    if key == "transport_mode":
        found = MODE_WORDS.get(found, found)
    elif key == "budget_scope":
        found = found.replace("_", " ")
    elif isinstance(found, list):
        found = ", ".join(found)
    return LABELS.get(key, key + " {}").format(found)


VEHICLE_FACTS = ("vehicle_condition", "vehicle_name", "vehicle_mileage", "vehicle_tank_litres", "vehicle_electric", "fuel_price_per_litre", "fuel_price_date")


def vehicle_state(session):
    ident = value(session.state, "vehicle_profile")
    bike = BikeProfile.objects.filter(user=session.user, pk=ident).first() if ident else None
    types = {"ride": ["motorcycle","scooter"], "roadtrip": ["car"]}.get(value(session.state,"transport_mode"))
    if bike and types and bike.vehicle_type not in types:  # a motorcycle's mileage says nothing about a trip by car
        bike = ident = None
        session.state.pop("vehicle_profile")
    for field in VEHICLE_FACTS:  # another vehicle's mileage or fuel price must not stay behind
        if str((session.state.get(field) or {}).get("source", "")).startswith(("vehicle_", "fuel_refill")):
            session.state.pop(field)
    if not bike and not ident and types:
        bike = BikeProfile.objects.filter(user=session.user,is_primary=True,vehicle_type__in=types).first()
        if bike:
            session.state["vehicle_profile"] = fact(bike.id,"configured_primary_vehicle",False,.85)
    if bike:
        from .travel.bike import bike_context
        context = bike_context(bike, end_date=value(session.state, "available_end_date"),
                               distance_km=session.itinerary.get("route", {}).get("distance_km_total") or (session.itinerary.get("route", {}).get("distance_km_one_way") or 0)*2)
        session.state["vehicle_condition"] = fact(context, "vehicle_records", True)
        for field in ("fuel_price_per_litre", "fuel_price_date"):
            if context.get(field) is not None:
                session.state[field] = fact(context[field], "fuel_refill_record", True)
        for field, val in {"vehicle_electric": bike.fuel_type == "electric", "vehicle_name": bike.display_name, "vehicle_mileage": bike.expected_mileage_kmpl,
                           "vehicle_tank_litres": bike.fuel_tank_capacity_l}.items():
            if val:
                # An unmatched vehicle's mileage and tank may be class defaults, so they are weaker evidence.
                estimate = bike.verification_status == "custom" and field != "vehicle_name"
                session.state[field] = fact(val, "vehicle_profile_estimate" if estimate else "vehicle_profile",
                                            session.state["vehicle_profile"].get("confirmed_by_user",False), .5 if estimate else .95)


def ready_prompt(session, prefix=""):
    state = session.state
    session.status = "needs_input"
    if not value(state, "trip_duration"):
        state["pending_question"] = fact("duration", "assistant", False)
        say(session, prefix+"How many days do you have? Approximate duration is fine.", ["2 days", "3 days", "4 days", "A long weekend"])
    elif not value(state, "origin"):
        state["pending_question"] = fact("origin", "assistant", False)
        say(session, prefix+"Where will you be starting from? A city is enough.")
    else:
        if not value(state, "budget") and not value(state, "budget_type"):
            state["budget_type"] = fact("moderate", "planning_assumption", False, .5)
            prefix += "I'll use mid-range estimates for now; tell me your budget whenever you like. "
        state.pop("pending_question", None)
        session.save()
        session.candidates = candidates_for(session.user, state)
        session.save(update_fields=["candidates"])
        queue_research(session)
        say(session, prefix+f"I'll compare places for {value(state, 'trip_duration')} days from {value(state, 'origin')}. Preliminary estimates are below; current research continues in the background.",
            ["Mountains", "Beach", "Nature", "Research thoroughly"])
    session.save()


def read_message(session_id, user, text):
    """The local model's reading of a message, taken before the chat is locked: it can take several seconds."""
    from .travel.understanding import read
    session = TravelPlanningSession.objects.filter(pk=session_id, user=user).only("state", "itinerary").first()
    if session is None or str(text).casefold().strip() in {"show more destinations", "previous destinations"}:
        return {}
    from apps.ml_engine.services.brain import try_examples
    recent = reversed(session.messages.order_by("-id").values_list("role", "text")[:4])
    return read(without_itinerary_commands(str(text)) if session.itinerary else text, pending=value(session.state, "pending_question"),
                recent=list(recent), lessons=try_examples(user, "travel_reading", limit=8) if settings.ALFRED_TRAVEL_LOCAL_READING else (),
                user=user)


def answer_message(session_id, user, text):
    """The local model's answer to a question about a planned trip, taken before the chat is locked."""
    from .travel.answers import answer
    session = TravelPlanningSession.objects.filter(pk=session_id, user=user).only("state", "itinerary").first()
    return answer(text, session.itinerary, session.state) if session is not None and session.itinerary else ""


def learn_correction(session, user, old_state):
    """Right after "I understood: ...", a message that changes one of those values teaches the reader (central brain)."""
    from apps.ml_engine.services.brain import try_remember
    from .travel.understanding import FIELDS
    corrected = {FIELDS[key]: value(session.state, key) for key in FIELDS
                 if old_state.get(key, {}).get("source") == "local_ai_reading" and key in session.state
                 and value(session.state, key) != value(old_state, key)}
    if not corrected:
        return False
    last = list(session.messages.order_by("-id").values_list("role", "text")[:2])
    if len(last) < 2 or last[0][0] != "assistant" or "I understood:" not in last[0][1] or last[1][0] != "user":
        return False
    return try_remember(user, "travel_reading", {"message": last[1][1][:400], "meant": corrected})


@transaction.atomic
def send_message(session_id, user, text, reading=None, answer=""):
    session = TravelPlanningSession.objects.select_for_update().get(pk=session_id, user=user)
    before, revision = deepcopy(session.itinerary), session.revision
    destination = value(session.state, "selected_destination")
    session = _send_message(session, user, text, reading, answer)
    if session.itinerary != before and session.revision == revision:
        session.revision += 1
        session.save(update_fields=["revision", "updated_at"])
    if session.itinerary and value(session.state, "selected_destination") != destination:
        queue_research(session, recheck=True, categories={"places", "hotels", "weather", "routing"})
    return session


def _send_message(session, user, text, reading=None, answer=""):
    text = str(text).strip()
    if not text or len(text) > 2000:
        raise ValidationError("Send a message of 1–2,000 characters.")
    if text.casefold() in {"show more destinations", "previous destinations"}:
        from .travel_research import TERMINAL
        TravelMessage.objects.create(session=session, role="user", text=text)
        if session.research_runs.filter(revision=session.revision).exclude(status__in=TERMINAL).exists():
            say(session, "Your current research is still queued or running. Wait before changing batches.")
            return session
        pool = value(session.state, "_destination_pool", [])
        previous = text.casefold().startswith("previous")
        current_offset = value(session.state, "_destination_offset", 0)
        offset = max(0, current_offset-3) if previous else current_offset+3
        if (value(session.state, "selected_destination") and not value(session.state, "_itinerary_stops")) or offset == current_offset or not 0 <= offset < len(pool):
            say(session, "No further destination batch is available. Change your trip preferences to start a new search.")
            return session
        session.revision += 1
        session.save(update_fields=["revision", "updated_at"])
        queue_research(session, batch_offset=offset)
        say(session, "The requested batch is saved and queued. Selection is unchanged; availability and access still need verification.")
        return session
    old_state = deepcopy(session.state)
    discovery_text = without_itinerary_commands(text) if session.itinerary else text
    session.state, notes = extract(session.state, discovery_text, reading)
    learn_correction(session, user, old_state)
    for stop in value(session.state, "_itinerary_stops", []):
        if any(str(term).casefold() in stop["name"].casefold() for term in value(session.state, "must_avoid", [])):
            raise ValidationError("Remove the destination from your ordered stops before excluding it from the trip.")
    if value(session.state,"requested_destination") != value(old_state,"requested_destination") and value(session.state,"requested_destination"):
        if value(session.state,"selected_destination") != value(session.state,"requested_destination"):
            session.itinerary = {}
            session.state.pop("_itinerary_stops", None)
            session.state.pop("selected_destination",None)
            session.state.pop("selected_location",None)
    timing_changed = any(value(session.state,k) != value(old_state,k) for k in ("available_start_date", "available_end_date", "trip_duration"))
    if timing_changed:
        from .travel.presentation import invalidate_trip_dates
        from .travel.links import external_links
        session.candidates = [invalidate_trip_dates(c) for c in session.candidates]
        for candidate in session.candidates:
            candidate["budget"] = budget_for(session.state, candidate)
            candidate["external_links"] = external_links(session.state, candidate)
        if session.itinerary:
            old_itinerary = invalidate_trip_dates(session.itinerary)
            selected = next((c for c in session.candidates if c["name"] == value(session.state, "selected_destination")), None)
            stops = value(session.state, "_itinerary_stops", [])
            if stops:
                stops = [invalidate_trip_dates(s) for s in stops]
                session.state["_itinerary_stops"] = fact(stops)
            if len(stops) > 1:
                session.itinerary = build_multi_stop_itinerary(session.state, stops)
            else:
                session.itinerary = build_itinerary(session.state, stops[0] if stops else selected) if selected or stops else old_itinerary
            price_inputs = ("origin", "transport_mode", "number_of_travelers", "budget", "budget_scope", "budget_type", "vehicle_mileage", "fuel_price_per_litre")
            if len(old_itinerary["days"]) == len(session.itinerary["days"]) and all(value(old_state, k) == value(session.state, k) for k in price_inputs):
                start = value(session.state, "available_start_date")
                for index, day in enumerate(old_itinerary["days"]):
                    day["date"] = str(date.fromisoformat(start) + timedelta(days=index)) if start else None
                session.itinerary["days"] = old_itinerary["days"]
                session.itinerary["budget"] = old_itinerary["budget"]
                session.itinerary["edits"] = old_itinerary["edits"]
            if not selected and not stops:
                session.itinerary.setdefault("checks", []).append("Dates changed; rebuild and review the duration and budget before saving.")
                session.itinerary["external_links"] = external_links(session.state, {"name": session.itinerary.get("destination")})
    TravelMessage.objects.create(session=session, role="user", text=text)
    lower = text.lower()
    if session.state != old_state:
        session.state.pop("_destination_pool", None)
        session.state.pop("_destination_offset", None)
        session.revision += 1
        stops = value(session.state, "_itinerary_stops", [])
        if stops and not timing_changed:
            # Changed travel inputs must not leave an old multi-stop price or activity plan.
            session.itinerary = build_multi_stop_itinerary(session.state, stops) if len(stops) > 1 else build_itinerary(session.state, stops[0])
    for key in ([] if session.itinerary else value(session.state, "preferred_trip_style", [])):
        if key not in value(old_state, "preferred_trip_style", []):
            learn(user, key, True, "Explicit statement: "+text[:160], 1, True)
    for key in value(session.state, "must_avoid", []):
        if key not in value(old_state, "must_avoid", []):
            learn(user, key, False, "Explicit avoidance: "+text[:160], 1, True)
    from .travel.intent import PROFILE_KEYS, research_categories
    for key in PROFILE_KEYS:
        if key in session.state and session.state[key] != old_state.get(key) and session.state[key].get("confirmed_by_user"):
            learn(user,key,value(session.state,key),"Explicit travel preference",1,True)
    vehicle_state(session)
    if session.title == "Your next escape" and value(session.state,"available_start_date"):
        session.title = date.fromisoformat(value(session.state,"available_start_date")).strftime("%B escape")
    session.save()
    prefix = " ".join(notes) + (" " if notes else "")
    if "continue" in lower and "previous" in lower and not session.plan_id:
        previous = TravelPlan.objects.filter(user=user).exclude(status="cancelled").exclude(itinerary={}).order_by("-updated_at").first()
        if previous:
            session.state = deepcopy(previous.planning_state)
            from .travel.packing import PRIVATE_PLAN_KEYS
            for key in PRIVATE_PLAN_KEYS:
                session.state.pop(key, None)
            session.itinerary = deepcopy(previous.itinerary)
            session.state["selected_destination"] = fact(previous.destination,"previous_trip",True)
            session.state["requested_destination"] = fact(previous.destination,"previous_trip",True)
            session.title = f"Continue {previous.title}"[:180]
            session.status = "draft"
            session.revision += 1
            session.save()
            say(session,"Loaded your previous trip into this draft. Its dates and external facts may be old; tell me the new dates to re-plan.",["Change dates","Recheck trip"])
        else:
            say(session,"No previous itinerary is saved yet. This conversation is retained; tell me the trip you want to continue.")
        return session
    if lower in {"show everything on a map", "show map", "map"}:
        say(session,"The map panel shows the available route and places. Missing coordinates or unverified routes are labelled.")
        return session
    if lower in {"accept weather alternatives", "apply weather alternatives"}:
        from .travel.presentation import age_saved_facts
        session.itinerary = age_saved_facts({"itinerary":session.itinerary})["itinerary"]
        proposals = session.itinerary.get("weather_proposals",[])
        for day in session.itinerary.get("days",[]):
            proposal = next((p for p in proposals if p.get("date") == day.get("date")),None)
            if proposal:
                for item in day["items"]:
                    if item["type"] in {"activity","trekking","photography"}:
                        item.update(title="Indoor local visit or rest; choose an open venue",type="backup",duration="Flexible",cost_note="Existing activity allowance retained")
                day["weather_adjustment"] = proposal["reason"]
        if proposals:
            session.itinerary["edits"].append({"request":text,"day":None})
            session.save()
        say(session,"Applied the proposed indoor/rest alternatives; existing budget allowances are retained." if proposals else "No current weather alternatives are available. Recheck the trip first.")
        return session
    if session.candidates and any(value(session.state, k) != value(old_state, k) for k in ("stay_booked", "booked_stay_cost")):
        for candidate in session.candidates:  # the estimate now counts the paid stay; no hotel search for it
            candidate["budget"] = budget_for(session.state, candidate)
        selected = next((c for c in session.candidates if c["name"] == value(session.state, "selected_destination")), None)
        if session.itinerary and selected:  # shortcut: a multi-stop itinerary keeps its old estimate until rebuilt
            session.itinerary["budget"] = selected["budget"]
        say(session, prefix + "The budget estimate below now uses it.", ["Show attractions", "Find offbeat places", "Change dates"])
        session.save()
        return session
    discovery_lower = discovery_text.lower()
    research_followup = bool(re.search(r"\b(?:check|find|show|compare|re-plan|replan|refresh|is|need)\b",discovery_lower) and re.search(r"\b(?:weather|rain|forecast|hotels?|attractions?|offbeat|availability|trains?|flights?|bus(?:es)?|permit|permission|open|unexplored|hidden|camping)\b",discovery_lower))
    route_change = any(value(session.state,k) != value(old_state,k) for k in ("avoid_expressways","avoid_tolls","scenic_preference"))
    if (research_followup or route_change) and session.candidates:
        queue_research(session,recheck=True,force=bool(re.search(r"\b(?:refresh|live refresh)\b",lower)),
                       categories=research_categories(text) | ({"routing"} if route_change else set()))
        reply = "I'll update research using your saved trip details and fresh cached results where available. Open Attractions, Find a stay or Map & routes below to explore the results."
        if "flight" in lower and not (value(session.state,"origin_airport") and value(session.state,"destination_airport")):
            reply += " For flight search, give the airport codes, for example BLR to CCJ; I won't guess the nearest airports."
        if answer and answer != NOT_FOUND:
            reply = answer + " I'm also refreshing this trip's research; the cards below update when it finishes."
        say(session,reply)
        return session
    if lower in {"compare", "compare destinations", "compare again"}:
        say(session, "Compare the options below. Estimates share the same budget assumptions; unknown facts are labelled.")
        return session
    if lower in {"research thoroughly", "deep research", "research more", "retry research", "recheck trip"}:
        if not session.candidates:
            ready_prompt(session, prefix)
        else:
            queue_research(session, deep=True, recheck=lower == "recheck trip", force=lower == "recheck trip")
            say(session, "Research is saved and queued. You can close this page; the results and sources will be here when you return.")
        return session
    choice = None
    option = re.search(r"(?:option|choose)\s*(\d)\b", lower)
    if option and 1 <= int(option[1]) <= len(session.candidates):
        choice = session.candidates[int(option[1])-1]
    for candidate in session.candidates:
        if (lower.rstrip(".! ") == candidate["name"].lower() or re.search(r"(?:choose|let's do|lets do|go with|select)\s+"+re.escape(candidate["name"].lower()), lower)):
            choice = candidate
    if lower in {"let's do that", "choose that", "choose it"}:
        choice = next((c for c in session.candidates if c["name"] == value(session.state, "referenced_destination")), None)
    if choice and ("what about" in lower or lower.endswith("?")):
        session.state["referenced_destination"] = fact(choice["name"], "conversation_reference", False)
        say(session, f"Option {session.candidates.index(choice)+1} is {choice['name']}. " + " ".join(choice["why"]) + " I haven't selected it yet.",
            ["Choose "+choice["name"], "Compare destinations"])
        session.save()
        return session
    if choice:
        session.state.pop("_itinerary_stops", None)
        from .travel.discovery import remember
        remember(user,choice,"accepted")
        session.state["selected_destination"] = fact(choice["name"])
        session.state["requested_destination"] = fact(choice["name"])
        session.state["selected_location"] = fact({k:choice[k] for k in ("id","name","lat","lon","region","country") if k in choice})
        session.status = "ready"
        session.itinerary = build_itinerary(session.state, choice)
        session.title = f"{choice['name']} escape"
        for style in choice["styles"]:
            learn(user, style, True, f"Accepted recommendation: {choice['name']}", .55)
        say(session, f"Great. {choice['name']} for {value(session.state, 'trip_duration')} days from {value(session.state, 'origin')}, "
            + (f"target ₹{value(session.state, 'budget'):,.0f}. " if value(session.state, "budget") else "with your chosen budget style. ")
            + "Your draft itinerary is ready below. Explore attractions and stays, then adjust the days or budget. Prices and access still need checking.",
            ["Show attractions", "Find hotels", "Find offbeat places", "Adjust budget", "Change dates"])
    elif lower in {"build itinerary", "build the itinerary"}:
        stops = value(session.state, "_itinerary_stops", [])
        selected = next((c for c in session.candidates if c["name"] == value(session.state, "selected_destination")), None)
        if not selected and not stops:
            say(session, "Choose a destination first, then I'll build one detailed itinerary.")
        else:
            session.itinerary = build_multi_stop_itinerary(session.state, stops) if len(stops) > 1 else build_itinerary(session.state, stops[0] if stops else selected)
            session.status = "ready"
            say(session, "Your flexible itinerary is ready. Review the day-by-day plan, budget and verification notes. Tell me what to change.",
                ["Make day 2 relaxed", "Reduce the budget", "Add one waterfall"])
    elif lower == "adjust budget":
        say(session, "What budget should I use? For example: ‘Budget ₹12,000 total’.")
    elif lower == "change dates":
        say(session, "Tell me the new dates, for example ‘2 October to 5 October 2026’, or a duration such as ‘4 days’.")
    elif "pillion" in lower:
        if session.state.get("pillion", {}).get("confirmed_by_user"):
            if session.itinerary and session.itinerary.get("bike"):
                session.itinerary["bike"]["pillion"] = value(session.state,"pillion")
                session.itinerary["checks"].append("Pillion changed: review luggage, rest breaks and a two-person budget before saving.")
            say(session, "I've updated the pillion preference. Use your vehicle's documented capacity, allow regular breaks, and verify road/weather suitability. Rebuild the itinerary to recalculate for the traveller count.", ["Build itinerary"])
        else:
            say(session, "I can adapt this trip for a pillion. Vehicle load limits and current road suitability need checking; I won't invent them. Shall I include a second traveller and recalculate?", ["Include pillion"])
    elif session.itinerary:
        if timing_changed:
            say(session, "Updated the dates and duration. Review the revised plan and recheck weather before saving.", ["Recheck trip"])
        else:
            edited, reply = edit_itinerary(session.itinerary, text, session.state)
            if edited:
                session.itinerary = edited
            asked_only = all(session.state.get(k) == old_state.get(k) for k in set(session.state) | set(old_state) if k != "research_categories")
            say(session, answer if answer and not edited and asked_only else reply)  # a question nothing else acted on
    else:
        if "cheaper" in lower:
            session.state["budget_type"] = fact("budget")
            if value(session.state, "budget"):
                session.state["budget"] = fact(round(value(session.state, "budget")*.8), "assistant_proposal", False, .6)
                prefix += "I'll compare options about 20% cheaper; this is a proposed target you can change. "
            session.revision += 1
        ready_prompt(session, prefix)
    session.save()
    return session


@transaction.atomic
def fill_plan(plan, session):
    """Put the chat's trip into the plan, without saving it. A download of a trip not saved yet uses this too."""
    from .travel.google_keep import saved_copy
    from .travel.packing import planning_state_with_checklist
    start, end = value(session.state, "available_start_date"), value(session.state, "available_end_date")
    plan.title = session.title
    plan.destination = value(session.state, "selected_destination") or None
    plan.start_date = date.fromisoformat(start) if start else None
    plan.end_date = date.fromisoformat(end) if end else None
    plan.budget = trip_budget(session.state) or session.itinerary.get("budget", {}).get("expected", 0)
    plan.transport_mode = value(session.state, "transport_mode", "mixed")
    state, itinerary = saved_copy(session)  # a saved trip never holds Google content; this chat still does, for a day
    plan.planning_state = planning_state_with_checklist(state, plan)
    plan.itinerary = itinerary
    return plan


def save_plan(session, draft=False):
    session = TravelPlanningSession.objects.select_for_update().get(pk=session.id)
    selected = value(session.state, "selected_destination")
    start, end = value(session.state, "available_start_date"), value(session.state, "available_end_date")
    if not draft and (not selected or not session.itinerary or not start or not end):
        raise ValidationError("Choose a destination, build the itinerary and confirm dates before saving a planned trip. You can save a draft now.")
    plan = TravelPlan.objects.select_for_update().get(pk=session.plan_id, user=session.user) if session.plan_id else TravelPlan(user=session.user)
    if not draft:
        # Save is explicit acceptance of the displayed core plan, including the
        # clearly labelled inferred year. Destination still requires selection.
        for key in ("available_start_date","available_end_date","budget_scope","budget"):
            if key in session.state:
                session.state[key] = fact(value(session.state,key),"saved_plan_confirmation",True)
    fill_plan(plan, session)
    plan.status = (session.status if session.status in {"researching","suggestions_ready"} else "draft") if draft else "planned"
    plan.vehicle_profile = BikeProfile.objects.filter(user=session.user, pk=value(session.state, "vehicle_profile")).first()
    if session.itinerary:
        plan.stay_details = session.itinerary["days"][0].get("stay", "")[:200]
    plan.full_clean()
    plan.save()
    session.plan = plan
    session.status = "draft" if draft else "planned"
    session.save()
    from .travel.providers.geocoding import google_unavailable
    from .travel_research import send_task
    if not google_unavailable():
        transaction.on_commit(lambda: send_task("keep_trip_addresses", plan.pk))
    if not draft:
        learned = {"typical_duration":plan.duration_days, "typical_spend":money_float(plan.budget), "preferred_transport":plan.transport_mode}
        if plan.budget_currency not in (None, "", "INR"):
            learned.pop("typical_spend")  # FIN-15: learned spend stays rupee; nothing is converted
        for key, val in learned.items():
            learn(session.user,key,val,f"Saved trip: {plan.title}",.5)
    say(session, "Draft saved. You can return to this conversation later." if draft else "Travel Plan saved with your itinerary, research and conversation. No retyping needed.")
    return plan
