"""Public web results for a general Ask ALFRED question: when the owner ticks "Look this up online", or when ALFRED decides
a plainly public question needs current or reference information that saved memories do not hold.

Only the question text leaves this PC. Automatic lookup sends general and current public questions that saved data does not
answer; a question that may be about someone's private life (a name, a relation, a health, legal or money-trouble word)
waits until the owner confirms the exact text, and one about the owner or with amounts, numbers, emails or keys never leaves.
No records, memories or history are ever sent. ALFRED does not cache the question or the results, but Wikipedia and
Google receive the text and may keep it under their own policies.
"""
import html
import re
from urllib.parse import quote_plus, urlsplit

import feedparser

from alfred_ai.services import public_http

from .prompt_injection import finding

USER_AGENT = "ALFRED-local/2.0 (personal desktop app)"  # never names the owner; Wikimedia accepts it (checked 2026-12-23)
# Amounts (digits or spelled out), long digit runs (account, card, phone and ID numbers), emails, keys and file paths stay on this PC.
_NUMBER = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen"
           "|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|half|couple")
_SCALE = "thousand|lakhs?|lacs?|crores?|million|billion"
PRIVATE_IN_QUESTION = re.compile(
    r"(?i)sk-[a-z0-9_-]{8,}|AKIA[A-Z0-9]{12,}|\b[a-z]:[\\/]|/(?:home|users|tmp)/|[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|(?:\d[ -]?){6,}|[$€£₹]\s*\d|\b(?:rs|inr|usd|eur|gbp)\.?\s*\d|\d[\d,.]*\s*(?:k|thousand|lakhs?|lacs?|crores?|cr|lpa|million|rupees?|inr|rs|/-)\b"
    rf"|\b(?:{_NUMBER})(?:[\s-]+(?:and|a|{_NUMBER}|{_SCALE}))*[\s-]+(?:{_SCALE}|rupees?|dollars?|euros?|pounds?|bucks|lpa)\b"
    r"|\b(?:password|passcode|otp|pin|cvv|secret|token|bearer|aadhaar|aadhar|pan number|ifsc)\b")
TAG = re.compile(r"<[^>]+>")
_PRIVATE_SPAN = re.compile(r"(?i)(?:" + PRIVATE_IN_QUESTION.pattern.removeprefix("(?i)") + r")(?:(?<!\s)[\w,./-]+)?")  # the whole amount, not its first digit


PRIVATE_MESSAGE = ("This question has details that look private (an amount, number, email or key), so ALFRED "
                   "did not search online. Ask it without those details.")


class PrivateQuestion(PermissionError):
    pass


_HINDI_PERSONAL = (r"\b(?:mer[aei]|mujh(?:e|ko|se)|maine|hamar[aei]|humar[aei]|hum(?:ko|ne|ein)|apn[aei]|aap(?:ka|ki|ke|ko|ne)"
                   r"|tum(?:ko|ne|he|hara|hari|hare)|ter[aei])\b|मेर|मुझ|मैं|हम|अपन|आप|तुम|तेर")
# Questions about the person or about ALFRED itself are answered from memory, never searched.
PERSONAL = re.compile(r"(?i)\b(?:my|me|mine|myself|i|i'm|i've|i'd|our|ours|we|you|your|alfred)\b|" + _HINDI_PERSONAL)
# Hindi in English letters, or a text in another script. ALFRED knows private words only in English, so such a question never
# goes out by itself; the owner can still tick "Look this up online".
# shortcut: Hindi and non-Latin scripts only; add word lists if people write in other languages with English letters.
NOT_ENGLISH = re.compile(r"(?i)[\u0370-\u1fff\u2c00-\ud7ff]|\b(?:kab|kya|kyu|kyun|kyon|kais[aei]|kitn[aei]|kaun|kahan|hai|hain|thi|hog[ai]"
                         r"|rah[aei]|karna|karo|karu|batao|nahi|nahin|chahiye|mileg[ai]|aayeg[ai]|hua|hui|aaj|ka|ki|ke"
                         r"|mein|mahin[ae]|saal|hafte|kal|pais[ae]|diy[ae]|liy[ae]|len[aei]|den[aei]|gay[aei]|kiya|aur|wal[aei]"
                         r"|biwi|patni|bet[ai]y[ao]n?|beti|bhai|bhaiya|beh[ae]n|bah[ae]n|didi|pitaji|mataji|chach[ai]|bhabhi|jija|devar|nanad"
                         r"|sasur|dost|sha+di|tala+q|karza?|udha+r|bima+ri?|ila+j|dawa+i|" + _HINDI_PERSONAL + r")\b"
                         r"|(?-i:\b(?:ko|se|ne)\b)")
# Words that mean the answer changes over time, so saved memories cannot hold it.
CURRENT = re.compile(r"(?i)\b(?:latest|today|tonight|tomorrow|yesterday|now|current(?:ly)?|recent(?:ly)?|news|this (?:week|month|year)"
                     r"|20\d\d|prices?|rates?|scores?|weather|forecast|who won|elections?|released?|launch(?:ed|es)?|happening|update[sd]?)\b")
# A question that leans on the chat so far ("what about its population?") needs that chat, so it stays with the local model.
FOLLOW_UP = re.compile(r"(?i)\b(?:it|its|that|this|those|these|they|them|their|there|he|she|him|her|his|same|also|else|above)\b|^\s*(?:and|so|then|what about|how about)\b")
GENERAL = re.compile(r"(?i)^\s*(?:who|what|when|where|which|why|how|is|are|was|were|does|did|tell me about|explain|define|meaning of)\b")

# With no reliable way to identify people in free text, automatic searches use complete public query patterns.
PUBLIC_LOOKUP = re.compile(
    r"(?i)(?:"
    r"(?:what (?:is|are) (?:an? )?|define |explain |meaning of )"
    r"(?:mutual funds?|index funds?|systematic investment plans?|exchange.traded funds?|compound interest|inflation|repo rate)"
    r"|how does (?:a sip|compound interest|an index fund) work"
    r"|what is the capital of (?:india|france|japan|germany|canada|australia|the united states)"
    r"|(?:what is the )?(?:current |latest )?repo rate(?: in india| news)?"
    r"|latest mutual fund news|who won the election today"
    r"|interest rates in (?:india|the us|the uk)(?: this year| today)?"
    r"|(?:petrol price|weather|weather forecast) in (?:bengaluru|bangalore|kolkata|mumbai|delhi|chennai|hyderabad|pune|mysuru)"
    r"(?: today| tomorrow)?"
    r")\??"
)


# Owner 2026-11-19: research by itself when saved data has nothing; 2026-11-20: online data without asking. Owner 2026-11-26:
# other people's family, health, legal or money matters are searched too. Only the owner's own ("my brother's divorce") stays
# here: such a question is never split into a public part.
PRIVATE_LIFE = re.compile(
    r"(?i)\b(?:friend|wife|husband|partner|son|daughter|mother|father|mom|dad|brother|sister|cousin|uncle|aunt|colleague|boss"
    r"|neighbou?r|girlfriend|boyfriend|ex|diagnos\w*|hiv|aids|cancer|pregnan\w*|depression|anxiety|therapy|treatment|disease"
    r"|illness|sick|arrest\w*|jail|court|lawsuit|divorce|affair|bankrupt\w*|debt|fired|laid off|rent|salary|avoid\w*"
    r"|pati|beta|saas|maa|papa|mummy|mam[ai]|dad[ai]|nan[ai])\b")  # Hindi family words that are also English ones: other Hindi is in NOT_ENGLISH


# Asking for someone's identity details ("What is the PAN of Asha?") is never a public question.
IDENTITY = re.compile(r"(?i)\b(?:pan\s+(?:card|no\.?|number|of)|aadhaa?r|passport\s+(?:no\.?|number|of)|account\s+(?:no\.?|number)"
                      r"|voter\s+id|uan|date of birth|dob|home address|phone number|mobile number)\b")


def known_names(user):
    """The first names, last names and dependents' names this person saved, lower case."""
    from apps.family.models import Dependent
    names = [getattr(user, "first_name", ""), getattr(user, "last_name", "")]
    names += Dependent.objects.filter(user=user).values_list("name", flat=True)
    return {word for name in names for word in re.findall(r"[^\W\d_]{3,}", (name or "").casefold())}


def about_someone(user, question):
    """True when a question asks for identity details or names someone this person saved: it is not sent out by itself
    and never joins the public answers every account's model learns from (audit B6b, 2026-12-09)."""
    return bool(IDENTITY.search(question) or known_names(user) & set(re.findall(r"[^\W\d_]{3,}", question.casefold())))


# The person's own records asked for without "my": "show the salary credited this month", "how much was spent on food".
OWN_RECORDS = re.compile(
    r"(?i)\b(?:spent|credited|debited|withdrawn|transactions?|(?:bank|account|card|loan) balances?|(?:bank|account|card) statements?|net worth(?! of\b)"
    r"|(?:expenses?|salary|income|savings|payments?|refunds?|purchases?) (?:received|made|paid|so far|(?:for |in |of )?(?:this|last|today|yesterday))"
    r"|(?:emis?|bills?|premiums?|instalments?) (?:due|paid|left|pending|unpaid|for |this |last ))"
    r"|^\s*(?:please )?(?:show|list|total|add up|sum up|summari[sz]e|count)\b(?!.*\b(?:news|headlines|weather|forecast|scores?|elections?)\b)")


def clearly_public(question):
    """A complete recognized public query, or a general or current one that is not about the owner, their records or ALFRED."""
    if PUBLIC_LOOKUP.fullmatch(question):
        return True
    return not PERSONAL.search(question) and not OWN_RECORDS.search(question) and not NOT_ENGLISH.search(question) and bool(GENERAL.search(question) or CURRENT.search(question))


def should_search(question, memories=()):
    """Look online by itself only for a plainly public question that saved memories do not answer."""
    try:
        question = check_public(question)
    except PrivateQuestion:
        return False
    return clearly_public(question) and (bool(CURRENT.search(question)) or not memories)


def public_part(question):
    """For a question that mixes the owner's details with a current public fact ("Is my 5 lakh FD rate good today?"), the
    question with amounts, identifiers and personal words taken out ("Is FD rate good today?"), so only that leaves this PC
    and the local model puts the answer together with the owner's own figures. None when nothing public is left to look up."""
    if not isinstance(question, str) or len(question) > 300 or PRIVATE_LIFE.search(question) or OWN_RECORDS.search(question) or NOT_ENGLISH.search(question):
        return None
    # shortcut: word-level removal, not understanding; a name or detail the patterns do not know stays in, as it does for any lookup.
    public = " ".join(PERSONAL.sub(" ", _PRIVATE_SPAN.sub(" ", question)).split())
    public = re.sub(r"\s+([?.,!])", r"\1", public)
    if public == " ".join(question.split()) or len(public.split()) < 3 or not CURRENT.search(public):
        return None
    try:
        return check_public(public)
    except PrivateQuestion:
        return None


def check_public(question):
    if not isinstance(question, str) or not question.strip() or len(question) > 300 or PRIVATE_IN_QUESTION.search(question):
        raise PrivateQuestion(PRIVATE_MESSAGE)
    return " ".join(question.split())


def _clean(text, limit):
    return html.unescape(TAG.sub("", text or "")).strip()[:limit]


# A proper name in the question ("Navtej Singh Johar v. Union of India"): Wikipedia ranks a whole question poorly
# (it returned articles that only mention the case) and the name itself well.
_NAME = re.compile(r"[A-Z][\w'’.-]*(?:\s+(?:v\.|vs\.?|of|and|the|de|for|[A-Z][\w'’.-]*))*")
_QUESTION_WORDS = {"what", "who", "when", "where", "which", "why", "how", "is", "are", "was", "were", "does", "did", "do", "tell",
                   "explain", "define", "i", "the", "a", "an"}
_JOINERS = {"v.", "vs", "vs.", "of", "and", "the", "de", "for"}
ARTICLE_CHARS = 6000  # about 1,500 tokens of each article, so the answer can give dates, who decided and what changed


def subject(question):
    """The longest proper name of two or more words in a question, or None: one word ("India", "FD") is too broad to lead."""
    names = []
    for match in _NAME.finditer(question):
        words = match.group().split()
        while words and words[0].lower() in _QUESTION_WORDS: words.pop(0)
        while words and words[-1].lower() in _JOINERS: words.pop()
        if len(words) >= 2: names.append(re.sub(r"['’]s$", "", " ".join(words)))
    return max(names, key=len, default=None)


def _article(key, deadline):
    """The article's own text, not just the search snippet; empty when it cannot be read or looks like an attack."""
    try:
        response = public_http.request("GET", "https://en.wikipedia.org/w/api.php", params={
            "action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1, "titles": key, "format": "json", "formatversion": 2},
            headers={"User-Agent": USER_AGENT}, max_bytes=2_000_000, deadline=deadline)
        text = _clean(response.json()["query"]["pages"][0].get("extract"), ARTICLE_CHARS)
    except (public_http.PublicHTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError, OSError):
        return ""
    return "" if finding(text) else text


def _wikipedia(question, deadline):
    pages, seen = [], set()
    name = subject(question)
    for text in ([name] if name and name != question else []) + [question]:  # the name first: it finds the article itself
        response = public_http.request("GET", "https://en.wikipedia.org/w/rest.php/v1/search/page",
            params={"q": text, "limit": 3}, headers={"User-Agent": USER_AGENT}, max_bytes=300_000, deadline=deadline)
        for page in response.json().get("pages", [])[:3]:
            if page.get("key") and page["key"] not in seen:
                seen.add(page["key"]); pages.append(page)
    found = [{"title": _clean(page.get("title"), 200), "snippet": _clean(page.get("excerpt"), 400) or _clean(page.get("description"), 400),
              "url": "https://en.wikipedia.org/wiki/" + quote_plus(str(page.get("key", "")).replace(" ", "_"), safe="_()"),
              "source": "Wikipedia", "published": ""} for page in pages[:3]]
    for item, page in list(zip(found, pages))[:2]:  # research: read the two best articles in full
        if text := _article(page["key"], deadline): item["text"] = text
    return found


def _news(question, deadline):
    response = public_http.request("GET", f"https://news.google.com/rss/search?q={quote_plus(question)}&hl=en-IN&gl=IN&ceid=IN:en",
        headers={"User-Agent": USER_AGENT}, content_types=("application/rss+xml", "application/xml", "text/xml"),
        max_bytes=2_000_000, deadline=deadline)
    return [{"title": _clean(entry.get("title"), 300), "snippet": _clean(entry.get("summary"), 400), "url": entry.get("link", ""),
             "source": _clean((entry.get("source") or {}).get("title"), 100) or "Google News", "published": entry.get("published", "")}
            for entry in feedparser.parse(response.content).entries[:5]]


def news(topic):
    """This week's headlines on a public topic the person asked to follow."""
    return [item for item in _news(check_public(topic) + " when:7d", None)
            if urlsplit(item["url"]).scheme == "https" and item["title"] and not finding(item["title"], item["snippet"])]


def search(question, *, deadline=None):
    """Up to eight public results as answer sources. A source that fails is skipped; the rest still count."""
    question = check_public(question)
    results = []
    for fetch in (_wikipedia, _news):
        try:
            results.extend(fetch(question, deadline))
        except (public_http.PublicHTTPError, ValueError, KeyError, TypeError, AttributeError, OSError):
            continue
    sources = []
    for item in results:
        if urlsplit(item["url"]).scheme == "https" and item["title"] and not finding(item["title"], item["snippet"]):
            sources.append({"ref": f"web-{len(sources) + 1}", "classification": "public_web_result", "url": item["url"], "data": item})
    return sources
