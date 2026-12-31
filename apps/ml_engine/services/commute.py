"""Commute costs (ALFRED 3.0: L3-COMMUTE): a regular trip on the person's own vehicle against the fares they know, for one month.

Fuel and wear come from the vehicle's own records, the rest from the person. A figure that is not known is named and the
total then says "at least". Where someone goes every day is sensitive, so trips live in the encrypted household vault. A
public transport answer from Google is worked out for one look and never saved. Nothing is booked.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import uuid4

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE, money_text

from .chat_reminders import ReminderError
from .household import _amount, _day, _text, editing, load
from .kitchen import _whole

MODES = {"cab": "Cab", "auto": "Auto rickshaw", "bus": "Bus", "metro": "Metro", "train": "Train", "shared": "Shared ride", "other": "Other"}
LIMITS = {"commutes": 20, "fares": 8}
TANKS = 5  # the newest full tanks: older ones were another season, tyre or engine state
SPAN = 1000  # kilometres of service history before a cost for each kilometre means anything
STALE = timedelta(days=90)
FORM = "Use the trip form's own fields."
CENT = Decimal("0.01")


def _places(value, name, high, places):
    try:
        number = Decimal(str(value).strip())
        if number.is_finite() and 0 < number <= high and number == number.quantize(Decimal(places)):
            return format(number.normalize(), "f")
    except InvalidOperation:
        pass
    raise ReminderError(f"{name}: write a number above zero, up to {high}.")


def _cost(value):
    """"" is not known; 0 is none to pay."""
    return "" if value in ("", None) else "0.00" if str(value).strip() in ("0", "0.0", "0.00") else _amount(value)


def _vehicles(user):
    from apps.mobility.models import BikeProfile
    return {str(row.pk): row for row in BikeProfile.objects.filter(user=user).order_by("-is_primary", "display_name")}


def _trip(user, fields, old):
    if set(fields) != {"name", "vehicle", "km", "times", "minutes", "tolls", "parking", "wear", "currency"} or fields["currency"] not in [code for code, _ in CURRENCY_CHOICES]:
        raise ReminderError(FORM)
    if not isinstance(fields["vehicle"], str) or fields["vehicle"] not in _vehicles(user):
        raise ReminderError("Choose one of your vehicles.")
    if old and old["fares"] and fields["currency"] != old["currency"]:
        raise ReminderError("The fares here are in another currency. Remove them first.")
    times = _whole(fields["times"], 1, 200, "Round trips in a month")
    if not times:
        raise ReminderError("Round trips in a month: write a whole number from 1 to 200.")
    return {"name": _text(fields["name"], 60, "Trip", required=True), "vehicle": fields["vehicle"], "km": _places(fields["km"], "Kilometres one way", 2000, "0.1"), "times": times,
            "minutes": _whole(fields["minutes"], 1, 1440, "Minutes one way"), "tolls": _cost(fields["tolls"]), "parking": _cost(fields["parking"]),
            "wear": _places(fields["wear"], "Wear for each kilometre", 1000, "0.01") if fields["wear"] not in ("", None) else "", "currency": fields["currency"], "fares": old["fares"] if old else {}}


def _fare(fields, today):
    if set(fields) != {"mode", "fare", "per", "on", "source", "minutes"} or fields["mode"] not in list(MODES) or fields["per"] not in ("ride", "month"):
        raise ReminderError(FORM)
    on = _day(fields["on"], "Fare seen on", required=True)
    if on > today.isoformat():
        raise ReminderError("The fare has a later date than today.")
    return {"mode": fields["mode"], "fare": _amount(fields["fare"]), "per": fields["per"], "on": on, "source": _text(fields["source"], 100, "Where the fare is from", required=True),
            "minutes": _whole(fields["minutes"], 1, 1440, "Minutes one way")}


def _running(user, profile, currency, alone):
    """(fuel for a kilometre, how), (wear for a kilometre, how, services whose cost is not counted) from this vehicle's own records,
    each None when they do not say."""
    from apps.mobility.models import BikeServiceRecord, FuelRefillLog
    from apps.mobility.services.bike_service_intelligence import full_tanks, vehicle_filters
    mine, _, _ = vehicle_filters(profile, alone)
    same = lambda row: (row.currency or RUPEE) == currency
    refills = list(FuelRefillLog.objects.filter(mine, user=user).order_by("refill_date", "id"))
    services = list(BikeServiceRecord.objects.filter(mine, user=user).exclude(service_type="accessory"))
    fuel, wear = (None, ""), (None, "", 0)
    tanks, priced = list(full_tanks(refills).values())[-TANKS:], [row for row in refills if row.total_cost and row.fuel_liters and same(row)]
    if tanks and priced:
        km, litres = (sum(Decimal(str(part)) for part in parts) for parts in zip(*tanks))
        price = Decimal(str(priced[-1].total_cost)) / Decimal(str(priced[-1].fuel_liters))
        fuel = price * litres / km, (f"{money_text(price, currency)} a litre at your refill on {priced[-1].refill_date:%d %b %Y}, and {(km / litres).quantize(Decimal('0.1'), ROUND_HALF_UP)} km a litre over your last "
                                     f"{len(tanks)} full tank{'s' if len(tanks) != 1 else ''}")
    when = lambda row: row.service_date if isinstance(row, BikeServiceRecord) else row.refill_date
    readings = sorted((row.odometer_km, when(row)) for row in (*refills, *services) if row.odometer_km)
    if readings and (span := readings[-1][0] - readings[0][0]) >= SPAN:
        # a service without a reading belongs to these kilometres when its day falls between the first and the last one
        inside = [row for row in services if (row.odometer_km > readings[0][0] if row.odometer_km else readings[0][1] < row.service_date <= readings[-1][1])]
        counted = [row for row in inside if row.cost and same(row)]
        if counted:
            spent, left_out = sum(Decimal(str(row.cost)) for row in counted), len(inside) - len(counted)
            wear = spent / span, f"{money_text(spent, currency)} of service and repairs over {span:,} km in your records" + (f", not counting {left_out} without a cost in this currency" if left_out else ""), left_out
    return fuel, wear


def _month(row, unit, per="ride"):
    return Decimal(unit) if per == "month" else Decimal(unit) * 2 * row["times"]


def _hours(row, minutes):
    return "" if minutes == "" else f"{format((Decimal(minutes * 2 * row['times']) / 60).quantize(Decimal('0.1'), ROUND_HALF_UP).normalize(), 'f')} hours a month"


def compare(row, fuel, wear):
    """The month on the own vehicle part by part, each fare for the same month, and which is lowest when that is certain."""
    money = lambda amount: money_text(amount, row["currency"])
    km = Decimal(row["km"]) * 2 * row["times"]
    if row["wear"]:
        wear = Decimal(row["wear"]), "the figure you typed", 0
    parts = [("Fuel", None if fuel[0] is None else fuel[0] * km, fuel[1] or "add your refills with a full tank, kilometres and cost, under Fuel"),
             ("Wear, service and repairs", None if wear[0] is None else wear[0] * km, wear[1] or f"add services with the kilometre reading over at least {SPAN:,} km, or type a figure"),
             ("Tolls", None if row["tolls"] == "" else Decimal(row["tolls"]) * row["times"], "for each round trip, as you typed" if row["tolls"] else "not written; 0 means none"),
             ("Parking", None if row["parking"] == "" else Decimal(row["parking"]), "for the month, as you typed" if row["parking"] else "not written; 0 means none")]
    parts = [(name, None if amount is None else amount.quantize(CENT, ROUND_HALF_UP), how) for name, amount, how in parts]
    own, missing = sum((amount for _, amount, _ in parts if amount is not None), Decimal(0)), [name for name, amount, _ in parts if amount is None]
    if wear[2]:
        missing.append(f"the cost of {wear[2]} service{'s' if wear[2] != 1 else ''}")
    fares = sorted(({"id": key, **fare, "total": _month(row, fare["fare"], fare["per"])} for key, fare in row["fares"].items()), key=lambda fare: (fare["total"], fare["mode"], fare["id"]))
    verdict = ""
    if fares:
        low, name = fares[0]["total"], MODES[fares[0]["mode"]]
        if own > low or own == low and missing:
            verdict = f"{name} costs less: {'at least ' if missing else ''}{money(own - low)} a month less than your own vehicle." if own > low else f"{name} costs no more than your own vehicle."
        elif not missing:
            verdict = f"{name} costs the same as your own vehicle." if own == low else f"Your own vehicle costs less: {money(low - own)} a month less than {name.lower()}."
        else:
            verdict = f"ALFRED cannot say which costs less until it knows: {', '.join(missing).lower()}."
    return {"km_month": format(km.normalize(), "f"), "parts": [{"name": name, "text": "not known" if amount is None else f"at least {money(amount)}" if name == parts[1][0] and wear[2] else money(amount), "how": how} for name, amount, how in parts],
            "own_text": f"at least {money(own)}" if missing else money(own), "missing": missing, "own_time": _hours(row, row["minutes"]), "verdict": verdict,
            "options": [{**{key: fare[key] for key in ("id", "mode", "on", "source")}, "name": MODES[fare["mode"]], "text": money(fare["total"]), "fare_text": f"{money(fare['fare'])} {'a month' if fare['per'] == 'month' else 'one way'}",
                         "time": _hours(row, fare["minutes"])} for fare in fares]}


def page(user, today):
    data, vehicles, rows, known = load(user), _vehicles(user), [], {}
    for key, row in data["commutes"].items():
        profile, which = vehicles.get(row["vehicle"]), (row["vehicle"], row["currency"])
        if which not in known:
            known[which] = _running(user, profile, row["currency"], len(vehicles) == 1) if profile else ((None, ""), (None, "", 0))
        shown = compare(row, *known[which])
        for option in shown["options"]:
            option["stale"] = date.fromisoformat(option["on"]) < today - STALE
        rows.append({"id": key, **{name: value for name, value in row.items() if name != "fares"}, "vehicle_name": profile.display_name if profile else "", **shown})
    return {"revision": data["revision"], "today": today.isoformat(), "trips": sorted(rows, key=lambda row: row["name"].lower()), "vehicles": [{"id": key, "name": row.display_name} for key, row in vehicles.items()]}


def change(user, action, fields, revision):
    from django.utils import timezone
    if not isinstance(fields, dict) or type(revision) is not int or action not in ("save_trip", "remove_trip", "save_fare", "remove_fare"):
        raise ReminderError(FORM)
    fields, today = dict(fields), timezone.localdate()
    with editing(user, revision) as data:
        rows, identity = data["commutes"], fields.pop("id", None)
        if (identity is not None or action != "save_trip") and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That trip is no longer in your list.")
        if action == "save_trip":
            if identity is None and len(rows) >= LIMITS["commutes"]:
                raise ReminderError(f"This list holds up to {LIMITS['commutes']} trips. Remove one first.")
            rows[identity or uuid4().hex[:12]] = _trip(user, fields, rows.get(identity))
        elif action == "save_fare":
            if len(rows[identity]["fares"]) >= LIMITS["fares"]:
                raise ReminderError(f"One trip holds up to {LIMITS['fares']} fares. Remove an old one first.")
            rows[identity]["fares"][uuid4().hex[:12]] = _fare(fields, today)
        elif action == "remove_fare":
            if set(fields) != {"fare"} or not isinstance(fields["fare"], str) or fields["fare"] not in rows[identity]["fares"]:
                raise ReminderError("That fare is no longer in your list.")
            del rows[identity]["fares"][fields["fare"]]
        elif fields:
            raise ReminderError(FORM)
        else:
            del rows[identity]


def transit(user, identity, origin, destination, today):
    """Google's public transport between two addresses, as a monthly cost of this trip. Not saved: Google limits keeping its content."""
    from apps.mobility.services.travel import trip_tools
    row = load(user)["commutes"].get(identity) if isinstance(identity, str) else None
    if row is None:
        raise ReminderError("That trip is no longer in your list.")
    try:
        found = trip_tools.transit(origin, destination)
    except ValueError as error:
        raise ReminderError(str(error)) from None
    routes = []
    for route in found["routes"]:
        fare = route["fare"]
        cost = "Google gives no fare" if not fare else f"{money_text(fare['amount'], fare['currency'])} one way, " + (
            f"{money_text(_month(row, fare['amount']), row['currency'])} a month" if fare["currency"] == row["currency"] else "in another currency than this trip, so no month is worked out")
        lines = [step["line"] or step["vehicle"] for step in route["steps"] if step["mode"] == "TRANSIT"]
        routes.append({"cost": cost, "time": _hours(row, route["minutes"] or ""), "minutes": route["minutes"], "lines": [line for line in lines if line]})
    return {"routes": routes, "on": today.isoformat(), "stale": found["stale"], "note": f"{found['note']} {found['attribution']}."}
