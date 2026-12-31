"""Reply watch (career-ops fe9cb888, MIT, modes/reply-watch.md; owner approval 2026-11-18 to read the mailbox).

ALFRED reads the person's own inbox read-only through the Gmail or Outlook permission they gave with their Career email
address (career_mail; owner decision 2026-11-19, no app password), sorts recent employer replies into Interview, Offer, Rejected, Assessment, Need action, Auto-confirmation or
Responded, and matches them to saved opportunities. Nothing is marked read, moved, stored or sent, and no mail reaches
any model: the sorting is plain rules. A suggested stage change applies only when the owner presses Apply, through the
same stage endpoint the tracker uses.
"""
from __future__ import annotations

import re

from . import career_mail
from .application_tracker import CLOSED_STAGES, STAGES, _clean

DAYS = 30
# First match wins; each rule quotes the phrase that triggered it.
RULES = (
    ("Rejected", "rejected", re.compile(r"\b(regret to inform|not (?:be )?moving forward|decided (?:to )?(?:proceed|move forward|go ahead) "
                                        r"with other|position has been filled|not been selected|(?:unable|not able) to (?:offer|make) you)\b", re.I)),
    ("Offer", "offer", re.compile(r"\b(offer letter|pleased to (?:offer|extend)|extend(?:ing)? (?:you )?an offer|job offer)\b", re.I)),
    ("Interview", "interview", re.compile(r"\b(interview|schedule a (?:call|chat)|your availability|calendly\.com|meet the team)\b", re.I)),
    ("Assessment", "assessment", re.compile(r"\b(assessment|coding (?:test|challenge)|take[- ]home|hackerrank|codility|online test)\b", re.I)),
    ("Auto-confirmation", "applied", re.compile(r"\b(thank you for (?:applying|your application)|(?:we have |we've )?received your "
                                                r"application|application (?:has been )?received)\b", re.I)),
    ("Need action", None, re.compile(r"\b(please (?:send|share|complete|provide|confirm)|action required)\b", re.I)),
)
# "Unable to make you a job offer" and "we never charge for a job offer" mention one without making it; "but" starts a new thought.
NOT_OFFERED = re.compile(r"(?:\b(?:not|unable|cannot|never|fake|fraudulent|beware|if you (?:receive|get))\b|n['’]t\b)(?:(?!\bbut\b)[^.!?\n]){0,120}$", re.I)
# "Not able to invite you to an interview" and "if you are selected for an interview" mention one without inviting.
NOT_INVITED = re.compile(r"(?:\b(?:not(?! hesitate| only)|unable|cannot)\b|n['’]t\b|\b(?:if|should) (?:you(?: are|['’]re)?|your \w+(?: is)?) "
                         r"(?:selected|shortlisted|chosen|successful)\b)[^.!?\n]{0,60}$"
                         # "we cannot ..." refuses to the end of its sentence, however long (career-ops d82567ab)
                         r"|\bwe(?: are|['’]re)? (?:\w+ly )?(?:cannot|can['’]t|can not|unable|not able)\b[^.!?\n]*$", re.I)
# "We cannot meet on site and would like to invite you to a video interview": a new wish to meet ends the refusal.
INVITED_AFTER = re.compile(r"\b(?:would|will|can|['’](?:d|ll)) (?:(?:like|love|be (?:happy|glad)) to )?(?:invite|schedule|arrange|set up|meet|$)", re.I)
MAIL_WORDS = r"(?:careers?|jobs?|hr|mail|hiring|talent|recruit(?:ing|ment)?|inc|llc|ltd|limited|pvt|corp|corporation|co|company|technolog(?:y|ies)|tech|labs|software|solutions|india|group|holdings|plc|gmbh)*"
ORDER = {stage: i for i, stage in enumerate(("evaluated", "applied", "responded", "assessment", "interview", "offer"))}
NOISE = re.compile(r"\b(newsletter|unsubscribe|job alert|jobs you may like|recommended jobs|webinar)\b", re.I)
SUFFIX = re.compile(r"\b(inc|llc|ltd|limited|pvt|private|corp|corporation|co|company|technologies|technology|labs|software|"
                    r"solutions|india|group|holdings|plc|gmbh)\b\.?", re.I)


def configured(user) -> bool:
    return career_mail.status(user)["reads_replies"]


def _words(text: str) -> list:
    return re.sub(r"[^a-z0-9]", " ", str(text or "").casefold()).split()


def _matches(message: dict, analyses: list) -> list:
    """The saved applications this email can be about: the company's, then the role it names. Two left means the person must say which."""
    labels = message["from"].rsplit("@", 1)[-1].casefold().replace("-", "").split(".")
    where, found = _words(f"{message['from_name']} {message['subject']}"), []
    for analysis in analyses:
        words = _words(SUFFIX.sub(" ", str(analysis.company or "").casefold()))
        joined = "".join(words)
        if words and (all(w in where for w in words) or any(
                label.startswith(joined) and re.fullmatch(MAIL_WORDS, label[len(joined):]) for label in labels)):
            found.append((len(words), analysis))
    # "Ola Electric" is not "Ola": the longest name that fits is the company meant.
    found = [analysis for size, analysis in found if size == max(size for size, _ in found)]
    for text in (message["subject"], message["body"]) if len(found) > 1 else ():
        said = f" {' '.join(_words(text))} "
        named = [(len(role), analysis) for analysis in found if (role := _words(analysis.job_title)) and f" {' '.join(role)} " in said]
        if named:
            return [analysis for size, analysis in named if size == max(size for size, _ in named)]
    return found


def _invited(before: str) -> bool:
    refused = NOT_INVITED.search(before)
    return not refused or bool(INVITED_AFTER.search(refused.group(0)))


def sort_replies(messages: list, analyses: list) -> list:
    """Each matched reply with its category, the phrase that decided it and the stage change it suggests (if any)."""
    open_ones = [a for a in analyses if isinstance(a.extracted_payload, dict) and a.company]
    found = []
    for message in messages:
        fits = _matches(message, open_ones)
        if not fits or NOISE.search(f"{message['subject']} {message['body'][:600]}"):
            continue  # recruiting noise and mail about no saved opportunity are left alone
        text = f"{message['subject']} {message['body']}"
        category, stage, quote = "Responded", "responded", ""
        for label, rule_stage, rule in RULES:
            hit = next((h for h in rule.finditer(text) if (label != "Interview" or _invited(text[:h.start()]))
                        and (label != "Offer" or not NOT_OFFERED.search(text[:h.start()]))), None)
            if hit:
                category, stage, quote = label, rule_stage, hit.group(0)
                break
        unsure = len(fits) > 1
        for analysis in fits:
            current = _clean(analysis.extracted_payload.get("application"))["stage"]
            # never a step backwards, a repeat, or a change to a closed opportunity
            step = stage in STAGES and current not in CLOSED_STAGES and stage != current and (
                stage in CLOSED_STAGES or ORDER.get(stage, 0) > ORDER.get(current, -1))
            found.append({"opportunity_id": analysis.pk, "company": analysis.company, "role": analysis.job_title or "",
                          "current_stage": current or "not set",
                          "category": f"{category}, but this email fits {len(fits)} of your applications. Move only the right one" if unsure else category,
                          "because": quote, "suggested_stage": stage if step else None, "on": message["on"],
                          "from": message["from"], "subject": message["subject"], "unsure": unsure, "mail_id": message.get("id") or ""})
    return found


# CAREER-04: new recruiter outreach, about no saved opportunity yet; the person chooses which ones to analyse.
LEAD = re.compile(r"\b(job description|jd|recruit(?:er|ing|ment)?|hiring|opening|job opportunity|career opportunity|"
                  r"position|your profile|role at)\b", re.I)
LEADS = 20


def new_leads(messages: list, analyses: list) -> list:
    """Unmatched emails that read like recruiter outreach (plain rules), newest first, with the phrase that decided it."""
    open_ones = [a for a in analyses if isinstance(a.extracted_payload, dict) and a.company]
    found = []
    for message in messages:
        text = f"{message['subject']} {message['body'][:1500]}"
        hit = LEAD.search(text)
        if not hit or not message.get("id") or NOISE.search(text) or _matches(message, open_ones):
            continue
        found.append({"mail_id": message["id"], "from": message["from"], "from_name": message["from_name"], "subject": message["subject"],
                      "on": message["on"], "because": hit.group(0), "attachment": bool(message.get("attachment"))})
        if len(found) == LEADS:
            break
    return found


def check(user) -> dict:
    from apps.career.models import CareerJobAnalysis

    if not configured(user):
        raise ValueError("Choose your Career email address in Settings and tick \"read email\" on its screen; reply watch reads that inbox.")
    analyses = list(CareerJobAnalysis.objects.filter(user=user).order_by("-updated_at", "-id")[:300])
    try:
        messages = career_mail.read_inbox(user, days=DAYS)
    except career_mail.MailError as exc:
        raise ValueError(str(exc)) from None
    return {"replies": sort_replies(messages, analyses), "leads": new_leads(messages, analyses), "checked_days": DAYS,
            "mailbox": career_mail.status(user)["address"],
            "basis": f"Read just now from your inbox (last {DAYS} days), read-only: nothing was marked read, moved or kept. "
                     "Sorted by plain rules; no AI read your mail. A change applies only when you press Apply, and a new "
                     "recruiter email is analysed and saved only when you press Analyse."}
