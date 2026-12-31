"""Scam check (ALFRED 3.0: L3-SCAM; owner 2026-12-28): the warning signs in a message, link or call the person pastes.

Fixed rules on this PC; nothing is sent, opened, looked up or saved. It names signs and what to do. It never says a message
is safe: a new trick has none of these signs.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

URL = "/household/#scamCheck"
MAX_TEXT = 5000
# One clause with no "not" or "never" before the verb: "the bank never asks you to share your OTP" is a warning, not a request.
_PLAIN = r"(?:^|[.!?;,\n])(?:(?!\b(?:not|never|without|dont)\b(?!\s+worry)|n['’]t\b(?!\s+worry))[^.!?;,\n])*?"
# What a caller did, in the person's own words: "he asked for my OTP". A bank's warning says "you", "your", "if" or "no one" instead.
_CALLER = (r"(?:^|[.!?;,\n])(?:(?!\b(?:not|never|without|dont|you|your|if|no|nobody|anyone|be|are)\b|n['’]t\b)[^.!?;,\n])*?"
           r"(?<!\bi )(?<!\bi have )(?<!\bi just )(?<!\bwe )\b(?:(?:asked|wanted|demanded)\b|(?:ask|want|need|demand)(?:s|ing)\b(?=[^.!?;,\n]{0,40}\b(?:me|my|our|us)\b))"
           r"(?:(?!\b(?:not|never|your|reset|change)\b|n['’]t\b)[^.!?;,\n]){0,50}")
SECRET = r"(?:otp|one[\s-]*time\s+pass\w*|upi\s*pin|atm\s*pin|m?pin(?!\s*code\b)|cvv|password)"
SIGNS = (  # (strong, title, why, pattern)
    (True, "Threat of arrest", "Police, CBI, customs and courts never arrest or question anyone on a video call. \"Digital arrest\" does not exist.",
     r"digital(?:ly)?\s+arrest|(?:arrest|warrant|\bfir\b|money\s+laundering|narcotic|illegal\s+drugs?).{0,120}(?:video\s*call|skype|whatsapp|parcel|aadha+r|stay\s+on)"
     r"|\b(?:cbi|police|customs|narcotics|enforcement\s+directorate)\b.{0,120}(?:video\s*call|skype)"
     r"|(?:parcel|courier|aadha+r|video\s*call).{0,120}(?:arrest|narcotic|money\s+laundering|illegal)"),
    (True, "Asks for an OTP, PIN or password", "No bank, shop or office ever needs these. Anyone who has them can empty the account.",
     rf"{_PLAIN}\b(?:share|send|tell|give|provide|confirm|forward|reply\s+with|read\s+out)\b[^.!?;,\n]{{0,50}}\b{SECRET}\b|{_CALLER}\b{SECRET}\b"),
    (True, "Says you must approve or scan to receive money", "A UPI PIN, a collect request or a QR scan only ever sends money out. Receiving needs none of them.",
     r"(?:scan|upi\s*pin|\bqr\b|collect\s+request|approve|accept).{0,80}\b(?:receive|refund|cashback|credited|reward)\b|\b(?:receive|refund|cashback|reward)\b.{0,80}(?:scan|upi\s*pin|\bqr\b|collect\s+request)"),
    (True, "Asks you to install a remote or unknown app", "These apps let a stranger see your screen and your codes.",
     r"any\s?desk|team\s?viewer|quick\s?support|rust\s?desk|air\s?droid|screen\s*shar\w*|\.apk\b|install.{0,40}\bapk\b"),
    (True, "Promises sure or very high profit", "No real investment guarantees a return. SEBI bans anyone from promising one.",
     r"guarante\w+\s+(?:return|profit|income)|(?:assured|fixed|sure[\s-]?shot|risk[\s-]?free)\s+(?:daily\s+)?(?:return|profit)|double\s+your\s+(?:money|investment)|\b\d{2,}\s*%\s*(?:daily|per\s+day|weekly|a\s+day)"),
    (True, "Pays for easy tasks", "Liking videos or rating hotels for pay starts with small payments, then asks for a deposit you never get back.",
     r"(?:like|rate|review|subscribe).{0,40}(?:video|channel|hotel|product|reel).{0,80}(?:earn|paid|pay|₹|rs\.?|inr)|(?:earn|get\s+paid).{0,60}(?:like|rating|reviewing|task).{0,40}(?:video|channel|hotel|telegram|daily)|telegram\s+task"),
    (True, "You won something you never entered", "Real prizes do not ask the winner to pay or to share bank details.",
     r"\b(?:lottery|lucky\s+draw|jackpot|\bkbc\b)|(?:you(?:'ve|\s+have)?\s+(?:been\s+selected|won))\b.{0,60}(?:prize|gift|₹|rs\.?|inr|lakh|crore|iphone|car|claim)"),
    (False, "Threatens to block or cut something", "A favourite way to make people act without checking. Look in the official app instead.",
     r"(?:kyc|pan|aadha+r|sim|account|card|electricity|power|fastag|net\s?banking|gas\s+connection).{0,90}\b(?:block\w*|suspend\w*|deactivat\w*|disconnect\w*|cut\s+off|frozen|freeze|terminat\w*)\b"),
    (False, "Rushes you", "Hurry is what stops people from checking. A real office gives you time.",
     r"\bimmediately\b|\burgent(?:ly)?\b|within\s+\d+\s*(?:hour|hr|min)\w*|(?:last|final)\s+(?:warning|reminder|notice)|today\s+itself|before\s+(?:midnight|tonight)|act\s+now"),
    (False, "Asks for money first", "Fees before a loan, job, parcel or prize are a common trick.",
     r"(?:processing|registration|clearance|release|verification|activation|file)\s+(?:fee|charge)s?|refundable\s+(?:deposit|security)|(?:pay|deposit).{0,30}(?:customs|token\s+amount)"),
    (False, "A \"relative\" or \"boss\" on a new number", "Call the person on the number you already have before doing anything.",
     r"(?:this\s+is\s+)?my\s+new\s+number|(?:lost|broke|broken|changed)\s+my\s+(?:phone|number)|\b(?:hi|hello|hey)\s+(?:mum|mom|dad|papa|maa|mummy)\b"),
    (False, "Asks for secrecy", "Someone who tells you not to speak to family or the bank wants no one to stop them.",
     r"(?:do\s+not|don'?t|never)\s+(?:tell|inform|talk\s+to|disclose|discuss).{0,40}(?:anyone|any\s?body|family|bank|police)|keep\s+(?:this|it)\s+(?:secret|confidential)"),
)
SIGNS = tuple((strong, title, why, re.compile(pattern, re.I | re.S)) for strong, title, why, pattern in SIGNS)
LINK = re.compile(r"\b(?:https?://|www\.)[^\s<>\"']+|\b(?:[a-z0-9-]+\.)+(?:com|in|net|org|info|xyz|top|online|site|shop|live|click|link|co|cc|ru|cn|app|io|me|ly|vip|club|buzz|icu)\b(?:/[^\s<>\"']*)?", re.I)
SHORT = {"bit.ly", "tinyurl.com", "t.co", "cutt.ly", "is.gd", "rb.gy", "goo.gl", "ow.ly", "shorturl.at", "tiny.cc", "s.id", "t.ly", "rebrand.ly"}
# A name in a link's address whose real sites are these. RBI moved Indian banks to .bank.in, so that ending is always theirs.
BRANDS = {"sbi": ("sbi.co.in", "onlinesbi.sbi", "onlinesbi.com", "sbicard.com", "sbimf.com", "sbilife.co.in", "sbigeneral.in", "sbi"), "hdfc": ("hdfcbank.com", "hdfc.com", "hdfcfund.com", "hdfclife.com", "hdfcergo.com", "hdfcsec.com", "hdfcsky.com"),
          "icici": ("icicibank.com", "icicidirect.com", "icicilombard.com", "iciciprulife.com", "icicipruamc.com"), "axisbank": ("axisbank.com", "axisbank.co.in"),
          "kotak": ("kotak.com", "kotaksecurities.com", "kotakmf.com", "kotaklife.com"), "paytm": ("paytm.com", "paytmbank.com", "paytmmoney.com"), "phonepe": ("phonepe.com",),
          "gpay": (), "amazon": ("amzn.in", "amzn.to", "amazonpay.in", *(f"amazon.{end}" for end in (  # the shops in Amazon's own list of its sites
              "in com com.au com.be com.br ca eg fr de ie it co.jp com.mx nl pl sg sa es se com.tr ae co.uk").split())), "flipkart": ("flipkart.com",), "incometax": ("incometax.gov.in", "incometaxindia.gov.in"),
          "uidai": ("uidai.gov.in",), "aadhaar": ("uidai.gov.in",), "epfo": ("epfindia.gov.in", "epfo.gov.in"), "irctc": ("irctc.co.in", "irctctourism.com"), "indiapost": ("indiapost.gov.in",),
          "fastag": ("npci.org.in", "nhai.org", "ihmcl.co.in"), "parivahan": ("parivahan.gov.in",), "netflix": ("netflix.com",), "whatsapp": ("whatsapp.com", "whatsapp.net")}
REPORT = [{"label": "Lost money? Call 1930 at once", "url": "tel:1930"}, {"label": "Report a cyber crime (cybercrime.gov.in)", "url": "https://cybercrime.gov.in/"},
          {"label": "Report a suspicious call or message (Chakshu)", "url": "https://sancharsaathi.gov.in/sfc/"}]
ASKED = re.compile(r"^(?:(?:is|could|can)\s+(?:this|it)(?P<message>\s+(?:message|sms|link|email|call|text))?(?:\s+be)?|check(?:\s+if)?\s+(?:this|it)(?:\s+(?:message|sms|link|email|text))?(?:\s+is)?(?:\s+for)?)"
                   r"\s+(?:an?\s+)?(?:scams?|fraud|fake|phishing|(?P<plain>genuine|real|safe))\b(?P<gap>[\s:?,.\-]*)(?P<text>.*)$", re.I | re.S)
LOST = re.compile(r"\b(?:took|taken|stole|stolen|lost|withdrew|withdrawn|debited|deducted|gone)\b.{0,60}\b(?:account|money|bank|card|wallet|rs|rupees)\b", re.I | re.S)


def _links(text):
    """What is wrong with each link, read from its address only; no link is opened."""
    found = []
    for raw in dict.fromkeys(match.group().rstrip(".,;:!?)]}") for match in LINK.finditer(text)):
        try:
            address = urlsplit(raw if "://" in raw else f"http://{raw}")
            host = (address.hostname or "").lower().removeprefix("www.")
        except ValueError:
            continue
        inside = lambda site: host == site or host.endswith(f".{site}")
        brand = next((name for name in BRANDS if re.search(rf"(?:^|[.-]){name}|{name}(?:$|[.-])", host)), None)
        if "@" in address.netloc:
            found.append((True, "Link that hides where it goes", "In a web address, what comes before the @ is only there to fool you. The real site is the name after it."))
        elif re.fullmatch(r"[\d.]+", host):
            found.append((True, "Link to a bare number address", f"{host} hides who owns the site. Real offices use their name."))
        elif "xn--" in host or not host.isascii():
            found.append((True, "Link with look-alike letters", f"{host} uses letters that only look like the real name."))
        elif brand and not inside("bank.in") and not inside("gov.in") and not any(inside(site) for site in BRANDS[brand]):
            found.append((True, "Link that borrows a known name", f"{host} contains \"{brand}\" but is not one of its known sites."))
        elif host in SHORT:
            found.append((False, "Shortened link", f"{host} hides where it really goes."))
    return found


def check(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Paste the message, link or what the caller said.")
    text = text[:MAX_TEXT]
    found = [(strong, title, why) for strong, title, why, pattern in SIGNS if pattern.search(text)] + _links(text)
    signs = list({title: {"title": title, "why": why, "strong": strong} for strong, title, why in found}.values())
    level = "high" if any(sign["strong"] for sign in signs) or len(signs) > 1 else "some" if signs else "none"
    return {"level": level, "signs": signs, "report": REPORT if level != "none" else [], "summary": {
        "high": "This looks like a scam. Do not pay, tap, install or share anything.",
        "some": "One warning sign. Check with the real office, using a number or app you already have, before you do anything.",
        "none": "None of the warning signs ALFRED knows. That does not prove it is safe: never share an OTP or PIN, and check with the real office yourself."}[level]}


def tip(today):
    """One of the signs above, a new one each Monday."""
    _, title, why, _ = SIGNS[(today.toordinal() - 1) // 7 % len(SIGNS)]
    return {"id": f"scam-tip:{title}", "title": title, "detail": f"{why} If you get one, paste it into Scam check. If money was lost, call 1930 at once.", "url": URL}


def asked(text):
    """The answer to "is this a scam: ..." in chat, or None when the text asks for something else."""
    from .everyday import LEAD
    match = ASKED.match(LEAD.sub("", text.strip())) if isinstance(text, str) else None
    if not match or len(match["text"].strip()) < 8:
        return None
    if match["plain"] and not match["message"] and match["gap"].isspace() and not LINK.search(match["text"]):
        return None  # "is it safe to invest in gold" is no message to check
    result = check(match["text"])
    if result["level"] == "none" and LOST.search(match["text"]):
        return "If money left your account without your OK, call 1930 at once, then your bank, and report it at cybercrime.gov.in. " + result["summary"]
    signs = " ".join(f"{number}. {sign['title']}: {sign['why']}" for number, sign in enumerate(result["signs"], 1))
    return " ".join(part for part in (result["summary"], signs, "If money already left, call 1930 at once and report it at cybercrime.gov.in." if result["level"] != "none" else "") if part)
