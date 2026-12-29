"""ASSIST2-025: sums and unit conversions counted by ALFRED itself, not guessed by a model. Exact Decimal arithmetic."""
import ast
import re
from decimal import Decimal, DecimalException

from .assistant_actions import UNITS as SCALE

LEAD = re.compile(r"^(?:hey\s+alfred[\s,]*)?(?:(?:what(?:'s| is)|how\s+much\s+is|calculate|compute|work\s+out|convert)\s+)?", re.I)
OPERATORS = ((r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\b(?:times|multiplied\s+by|into)\b|[×✕]|(?<=\d)\s*x\s*(?=\d)", "*"),
             (r"\b(?:divided\s+by|over)\b|÷", "/"))
PERCENT_OF = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent)\s+of\s+", re.I)
SCALED = re.compile(r"(\d+(?:\.\d+)?)\s*(" + "|".join(sorted(SCALE, key=len, reverse=True)) + r")\b", re.I)
_PCT = r"(?P<p>\d+(?:\.\d+)?)\s*(?:%|per\s?cent)"
_AMOUNT = r"(?P<n>\d+(?:\.\d+)?)"
_ADDED = r"(?P<name>[csi]?gst|vat|tax|tip|service\s+charge)"
_TAKEN = r"(?P<name>discount|off)"
PERCENT_ADDED = (re.compile(rf"^(?:add\s+)?{_PCT}\s*{_ADDED}\s+(?:on|to)\s+{_AMOUNT}$", re.I),
                 re.compile(rf"^{_AMOUNT}\s*(?:\+|plus|with)\s*{_PCT}(?:\s*{_ADDED})?$", re.I))
PERCENT_TAKEN = (re.compile(rf"^{_PCT}\s*{_TAKEN}\s+(?:on\s+)?{_AMOUNT}$", re.I),
                 re.compile(rf"^{_AMOUNT}\s*(?:-|minus|less|with)\s*{_PCT}(?:\s*{_TAKEN})?$", re.I))
SUM = re.compile(r"^[\d.+\-*/() ]+$")
DATE_LIKE = re.compile(r"^\s*(?:\d{1,2}|(?:19|20)\d{2})[-/]\d{1,2}([-/]\d{1,4})?\s*$")  # "24/7", "2026-12-13"
_UNITS = {  # kind: {name written in the answer: (how it is written in a question, size in the kind's base unit)}
    "length": {"mm": ("mm|millimet(?:er|re)s?", "0.001"), "cm": ("cms?|centimet(?:er|re)s?", "0.01"), "m": ("m|met(?:er|re)s?", "1"),
               "km": ("kms?|kilomet(?:er|re)s?", "1000"), "inches": ("in|inch(?:es)?", "0.0254"), "feet": ("ft|foot|feet", "0.3048"),
               "yards": ("yards?|yd", "0.9144"), "miles": ("miles?|mi", "1609.344")},
    "weight": {"g": ("g|gms?|grams?", "1"), "kg": ("kgs?|kilos?|kilograms?", "1000"), "tonnes": ("tonnes?|tons?", "1000000"),
               "quintals": ("quintals?", "100000"), "ounces": ("oz|ounces?", "28.349523125"), "pounds": ("lbs?|pounds?", "453.59237"),
               "tola": ("tolas?", "11.6638038")},
    "volume": {"ml": ("ml|millilit(?:er|re)s?", "0.001"), "litres": ("l|lit(?:er|re)s?", "1"), "US gallons": ("gallons?", "3.785411784")},
    "area": {"square feet": ("sq\\.?\\s?ft|square\\s+(?:foot|feet)", "0.09290304"), "square metres": ("sq\\.?\\s?m|square\\s+met(?:er|re)s?", "1"),
             "square yards (gaj)": ("gaj|sq\\.?\\s?yards?|square\\s+yards?", "0.83612736"), "cents": ("cents?", "40.468564224"),
             "acres": ("acres?", "4046.8564224"), "hectares": ("hectares?", "10000")},
    "speed": {"km/h": ("km/?h|kmph|kph|kilomet(?:er|re)s\\s+(?:per|an)\\s+hour", "1"), "mph": ("mph|miles\\s+(?:per|an)\\s+hour", "1.609344"),
              "m/s": ("m/s|met(?:er|re)s\\s+(?:per|a)\\s+second", "3.6")},
    "temperature": {"°C": ("°?\\s?c|celsius|centigrade", None), "°F": ("°?\\s?f|fahrenheit", None)},
}
_NAME = "|".join(sorted((written for units in _UNITS.values() for written, _ in units.values()), key=len, reverse=True))
_NUMBER = r"(?P<n>-?\d+(?:\.\d+)?)"
TO = re.compile(rf"^{_NUMBER}\s*(?:degrees?\s+)?(?P<a>{_NAME})\s+(?:to|in|into|as)\s+(?:degrees?\s+)?(?P<b>{_NAME})$", re.I)
HOW_MANY = re.compile(rf"^how\s+many\s+(?P<b>{_NAME})\s+(?:are\s+)?(?:there\s+)?(?:in|is|are|make)\s+{_NUMBER}\s*(?P<a>{_NAME})$", re.I)


def _plain(value):
    value = value.quantize(Decimal("0.0001")) if value == 0 or abs(value) >= Decimal("0.01") else +value.normalize()
    whole, _, rest = format(value, "f").partition(".")
    rest = rest.rstrip("0")
    return f"{int(whole):,}" + (f".{rest}" if rest else "") if whole not in ("0", "-0") else (f"{whole}.{rest}" if rest else "0")


def _count(node, text):
    if isinstance(node, ast.Constant):
        return Decimal(ast.get_source_segment(text, node))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _count(node.operand, text)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = _count(node.left, text), _count(node.right, text)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
    raise ValueError("Only +, -, * and / are counted here.")


def _find(written):
    for kind, units in _UNITS.items():
        for name, (pattern, size) in units.items():
            if re.fullmatch(pattern, written, re.I):
                return kind, name, size
    return None


def _convert(match):
    (kind, name, size), (other, to_name, to_size) = _find(match["a"]), _find(match["b"])
    if kind != other or name == to_name:
        return None
    value = Decimal(match["n"])
    if kind == "temperature":
        result = value * 9 / 5 + 32 if name == "°C" else (value - 32) * 5 / 9
        return f"{_plain(value)} {name} is {_plain(result.quantize(Decimal('0.1')))} {to_name}."
    return f"{_plain(value)} {name} is {_plain(value * Decimal(size) / Decimal(to_size))} {to_name}."


def _percent(text):
    """"18% gst on 500", "500 + 18%", "20% off 1500": the share and what it makes, or None. A bare "500 with 5%" adds nothing."""
    for patterns, sign in ((PERCENT_TAKEN, -1), (PERCENT_ADDED, 1)):
        for pattern in patterns:
            if (match := pattern.match(text)) and (match["name"] or not re.search(r"\bwith\b", text, re.I)):
                share, amount = Decimal(match["p"]), Decimal(match["n"])
                part = amount * share / 100
                name = (match["name"] or "").lower()
                label = {"off": " discount", "": ""}.get(name, f" {name.upper() if name.endswith('gst') or name == 'vat' else name}")
                return (f"{_plain(share)}%{label} on {_plain(amount)} is {_plain(part)}, which "
                        f"{'makes' if sign > 0 else 'leaves'} {_plain(amount + sign * part)}.")
    return None


def quick_maths(query):
    """The worked-out answer to a plain sum or unit conversion, or None for anything else."""
    if not isinstance(query, str) or len(query) > 120:
        return None
    text = LEAD.sub("", " ".join(query.split())).rstrip(" ?=.!")
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    if match := TO.match(text) or HOW_MANY.match(text):
        try:
            return _convert(match)
        except DecimalException:  # more digits than can be shown exactly
            return None
    asked = text
    text = SCALED.sub(lambda m: format(Decimal(m[1]) * SCALE[m[2].lower()], "f"), re.sub(r"₹\s*|\brs\.?\s*(?=\d)", "", text, flags=re.I))
    try:
        if worked := _percent(text.strip()):
            return worked
    except DecimalException:
        return None
    for pattern, sign in OPERATORS:
        text = re.sub(pattern, sign, text, flags=re.I)
    text = PERCENT_OF.sub(r"\1/100*", text).strip()
    if not SUM.match(text) or DATE_LIKE.match(text) or "**" in text or "//" in text or len(re.findall(r"\d+(?:\.\d+)?", text)) < 2:
        return None
    try:
        return f"{asked} = {_plain(_count(ast.parse(text, mode='eval').body, text))}"
    except ZeroDivisionError:
        return "Nothing can be divided by zero."
    except (SyntaxError, ValueError, DecimalException, RecursionError):
        return None
