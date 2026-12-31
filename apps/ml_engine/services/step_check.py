"""Recompute the arithmetic the local model writes out (2026-12-13).

The trained 4B works sums in written steps ("12% of 2,450 = 294. 2,450 + 294 = 2,744"). When one step's result is wrong,
every later step carries the error. Each "expression = number" step is worked out again with Decimal; a wrong result is
replaced, and that wrong figure is replaced wherever it is used afterwards, so the chain and the final answer agree.
Only figures the model itself calculated change: a step with a word in it, or a result in another unit ("= 12%", "= 3 lakh",
"= 1.3 km" from metres), is left alone.
"""
from __future__ import annotations

import ast
import operator
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

NUMBER = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
TERM = rf"(?:₹\s?)?(?:{NUMBER})%?"
EXPR = rf"\(*\s*{TERM}\s*\)*(?:\s*(?:[-+×*÷/]|x|of)\s*\(*\s*{TERM}\s*\)*)+"
END = r"(?![\d,]*\.?\d)"  # the whole number: "1,345" is not the start of "1,345.08"
SEGMENT = rf"(?:{EXPR}|(?:₹\s?)?(?:{NUMBER}))"
CHAIN = re.compile(rf"(?<![\d,.])(?P<first>{EXPR})(?P<rest>(?:\s*=\s*{SEGMENT})+){END}")
PLAIN = re.compile(rf"(?P<rupee>₹\s?)?(?P<number>{NUMBER})")
MOST_FIXES = 2
SCALED = re.compile(r"\s*(?:%|(?:per\s?cent|percent|k|thousand|lakhs?|lacs?|crores?|cr|l|million|mn|billion|bn|paise)\b)", re.I)
UNIT = re.compile(r"\s*[A-Za-z]")
MONEY = re.compile(r"\s*(?:rs|inr|rupees?|usd|dollars?|eur|euros?|gbp|pounds?)\b\.?", re.I)
PERIOD = re.compile(r"\s*(?:(?:a|an|per|each|every)\s+(?:day|week|month|quarter|year)|/\s*(?:day|week|month|year)|(?:dai|week|month|quarter|year)ly)\b", re.I)
CONVERSIONS = (7, 12, 24, 60, 100, 1000)  # days, months, hours, minutes, centimetres or percent, grams and metres
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _value(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return Decimal(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        return OPS[type(node.op)](_value(node.left), _value(node.right))
    raise ValueError("not arithmetic")


def evaluate(expr: str) -> Decimal | None:
    """The exact value of a written step such as "12% of 2,450" or "(1,120 + 224) + (0.9 + 0.18)", or None."""
    text = re.sub(rf"({NUMBER})\s*%\s*of\b", r"\1/100*", expr.replace("₹", "").replace("×", "*").replace("÷", "/"))
    text = re.sub(r"(?<=[\d)])\s*x\s*(?=[\d(])", "*", text)
    text = re.sub(r"(?<![\d.,/])(\d+(?:\.\d+)?/\d+(?:\.\d+)?)(?![\d.,/])", r"(\1)", text)  # "6 ÷ 1/3": 1/3 is one number
    if re.search(r"[A-Za-z%]", text):
        return None
    text = re.sub(NUMBER, lambda m: repr(m.group().replace(",", "")), text)  # each number as an exact Decimal string
    try:
        with localcontext() as context:
            context.prec = 34
            return _value(ast.parse(text.strip(), mode="eval").body)
    except (SyntaxError, ValueError, ArithmeticError, InvalidOperation, RecursionError):
        return None


def _converted(value: Decimal, number: Decimal, unit: Decimal) -> bool:
    """The shown number is the value in another unit, rounded or cut off ("50 + 50 = 1 hour 40 minutes")."""
    return bool(number) and any(-unit / 2 <= result - number < unit for c in CONVERSIONS for result in (value / c, value * c))


def _written(value: Decimal, like: str) -> str:
    """value with as many decimals as the model's figure (two when it dropped a fraction) and the same digit grouping."""
    places = len(like.split(".")[1]) if "." in like else 0
    if not places and value != value.to_integral_value():
        places = 2
    rounded = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{abs(rounded):.{places}f}".partition(".")
    if "," in like:
        head, tail = whole[:-3], whole[-3:]
        size = 2 if re.search(r"\d,\d{2},\d{3}", like) else 3  # Indian lakh grouping when the model used it
        groups = []
        while head:
            groups.insert(0, head[-size:])
            head = head[:-size]
        whole = ",".join([*groups, tail])
    return ("-" if rounded < 0 else "") + whole + (f".{fraction}" if fraction else "")


def _swap(text: str, fixes: dict) -> str:
    for old, new in fixes.items():
        text = re.sub(rf"(?<![\d,.]){re.escape(old)}{END}", new, text)
    return text


def correct(answer: str) -> tuple[str, int]:
    """The answer with wrong arithmetic steps fixed, and how many steps the model itself got wrong."""
    if not isinstance(answer, str):
        return answer, 0
    text, at, fixes, wrong = answer, 0, {}, 0
    while (match := CHAIN.search(text, at)) is not None:
        first = _swap(match["first"], fixes)
        value, raw = evaluate(first), evaluate(match["first"])  # raw: as written, before earlier fixes flow in
        parts = re.split(r"(\s*=\s*)", match["rest"])  # ["", " = ", segment, " = ", segment, ...]
        for n in range(2, len(parts), 2):
            plain = PLAIN.fullmatch(parts[n])
            if not plain:  # "= 1,344 + 1.08 = 1,345.08" or "826 × 5 = 826 + 826 = 1,652; …": the result is checked
                raw = evaluate(parts[n])  # against this nearest expression, not the first one
                parts[n] = _swap(parts[n], fixes)
                value = evaluate(parts[n])
                continue
            shown = plain["number"]
            unit = Decimal(1).scaleb(-(len(shown.split(".")[1]) if "." in shown else 0))
            number = Decimal(shown.replace(",", ""))
            after = text[match.end():] if n == len(parts) - 1 else ""  # the words behind the last result
            money = MONEY.match(after)  # money has no smaller unit here; only its period can change ("500 rupees a month")
            other_unit = PERIOD.match(after, money.end() if money else 0) if money or plain["rupee"] else UNIT.match(after)
            if SCALED.match(after) or (value is not None and other_unit and _converted(value, number, unit)):
                continue
            if value is not None and abs(value - number) >= unit:  # within the last digit: rounding
                fixes[shown] = _written(value, shown)
                wrong += raw is None or abs(raw - number) >= unit  # a slip of its own, not one carried from an earlier step
            parts[n] = (plain["rupee"] or "") + fixes.get(shown, shown)
        rest = "".join(parts)
        text = text[:match.start()] + first + rest + text[match.end():]
        last = rest.rsplit("=", 1)[1].strip()
        at = match.start() + len(first) + len(rest) - len(last)  # the last result can begin the next step
    if wrong > MOST_FIXES:  # one slip is one fix; many mean the steps were read in a way the model did not mean
        return answer, 0
    if fixes:  # the corrected figures in the words after the last step ("Answer: …")
        text = text[:at] + _swap(text[at:], fixes)
    return text, wrong
