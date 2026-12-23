"""Search job sites for the owner's target roles (owner 2026-12-18: "Other job scanners (Hacker News, Seek and others)").

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commit fc4f62aa, MIT License, Copyright (c) 2026
Santiago Fernández de Valderrama): the endpoints and fields of providers/hackernews.mjs, himalayas.mjs, jobicy.mjs,
workingnomads.mjs, weworkremotely.mjs, 4dayweek.mjs, mycareersfuture.mjs and pythonorg.mjs; and at commit 7e3cf45b amazon.mjs,
google.mjs, ibm.mjs, epam.mjs, tiktok.mjs, remote-com.mjs, eightfold.mjs (Microsoft, Netflix), internshala.mjs,
a16z-speedrun-talent.mjs, cryptocurrencyjobs.mjs, nodesk.mjs, jobspresso.mjs, startup-jobs.mjs, arbeitsagentur.mjs, nofluffjobs.mjs,
justjoin.mjs, landingjobs.mjs, thehub.mjs, remotli.mjs, platsbanken.mjs, itjobs.mjs, getonbrd.mjs, higheredjobs.mjs, kalibrr.mjs and
yourator.mjs; and at commit 3669d390 solidjobs.mjs, manfred.mjs and gupy.mjs. No upstream code is copied. Only free public APIs and feeds are read, and only the role words are sent. SEEK, Jobstreet and The Muse refuse
automated readers and Instahyre's list API is gone (all checked 2026-12-18), so they and Naukri are search links the owner
opens. Remotive, Arbeitnow and Remote OK are already read by "Suggest openings" (job_intelligence.JOB_FEED_ADAPTERS) and
are not repeated here.
"""
from __future__ import annotations

import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode

from django.utils import timezone

from alfred_ai.services import public_http

from .application_kit import _role_tokens
from bs4 import BeautifulSoup

from .job_sources import (BoardUnavailable, child, day, dicts, eightfold, get_json, get_xml, ids, local, place, places, remote, row,
                          sub, text)

LIMIT = 80


def _hn(query):
    found = get_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5")
    story = next((h for h in found.get("hits") or [] if isinstance(h, dict) and re.match(r"Ask HN: Who is hiring", str(h.get("title") or ""))), None)
    if not story or not re.fullmatch(r"\d{1,12}", str(story.get("objectID") or "")):
        raise BoardUnavailable("api_error")
    # The whole thread is ~450 KB and slow; Algolia's comment search returns only the comments naming the role.
    found = get_json(f"https://hn.algolia.com/api/v1/search?" + urlencode(
        {"tags": f"comment,story_{story['objectID']}", "query": query, "hitsPerPage": 200}))
    out = []
    for comment in (c for c in found.get("hits") or [] if isinstance(c, dict) and c.get("comment_text")
                    and str(c.get("parent_id")) == str(story["objectID"]) and re.fullmatch(r"\d{1,12}", str(c.get("objectID") or ""))):
        comment = {**comment, "text": comment["comment_text"], "id": comment["objectID"]}
        first = text(re.split(r"<p>|\n", str(comment["text"]), maxsplit=1)[0])
        parts = [p.strip() for p in first.split("|") if p.strip()]
        if len(parts) < 2:
            continue
        link = re.search(r'href="(https?://[^"]+)"', html.unescape(str(comment["text"])))  # HN writes "/" as &#x2F;
        job = row(parts[1], link[1] if link else f"https://news.ycombinator.com/item?id={comment['id']}",
                  parts[2] if len(parts) > 2 else "", day(comment.get("created_at")), remote("", first))
        if job:
            out.append({**job, "company": parts[0][:80], "discussion": f"https://news.ycombinator.com/item?id={comment['id']}"})
    return out


def _himalayas(query):
    found = get_json("https://himalayas.app/jobs/api/search?" + urlencode({"q": query}))
    return [{**job, "company": text(j.get("companyName"))} for j in found.get("jobs") or [] if isinstance(j, dict)
            for job in [row(j.get("title"), j.get("guid") or j.get("applicationLink"),
                            ", ".join(map(str, j.get("locationRestrictions") or [])) or "Anywhere",
                            day(j["pubDate"] * 1000) if isinstance(j.get("pubDate"), (int, float)) else day(j.get("pubDate")), True)] if job]


def _jobicy(query):
    found = get_json("https://jobicy.com/api/v2/remote-jobs?" + urlencode({"count": 50, "tag": query}))
    return [{**job, "company": text(j.get("companyName"))} for j in found.get("jobs") or [] if isinstance(j, dict)
            for job in [row(j.get("jobTitle"), j.get("url"), j.get("jobGeo") or "Anywhere", day(j.get("pubDate")), True)] if job]


def _working_nomads(query):
    found = get_json("https://www.workingnomads.com/api/exposed_jobs/")
    return [{**job, "company": text(j.get("company_name"))} for j in found if isinstance(j, dict)
            for job in [row(j.get("title"), j.get("url"), j.get("location") or "Anywhere", day(j.get("pub_date")), True)] if job] \
        if isinstance(found, list) else []


def _we_work_remotely(query):
    out = []
    for item in (n for n in get_xml("https://weworkremotely.com/remote-jobs.rss").iter() if local(n.tag) == "item"):
        company, _, title = child(item, "title").partition(": ")
        job = row(title or company, child(item, "link"), child(item, "region") or "Anywhere", day(child(item, "pubDate")), True)
        if job:
            out.append({**job, "company": text(company) if title else ""})
    return out


def _four_day_week(query):
    found = get_json("https://4dayweek.io/api/v2/jobs")
    out = []
    for j in (j for j in found.get("data") or [] if isinstance(j, dict)):
        locs = [loc for loc in j.get("locations") or [] if isinstance(loc, dict)]
        company = j.get("company") if isinstance(j.get("company"), dict) else {}
        job = row(j.get("title"), j.get("url"), " · ".join(place(loc.get("city"), loc.get("country")) for loc in locs[:3]),
                  day(j.get("posted_at") or j.get("published_at") or j.get("created_at")), remote(j.get("work_arrangement")))
        if job:
            out.append({**job, "company": text(company.get("name") or j.get("company_name"))})
    return out


def _mycareersfuture(query):
    found = get_json("https://api.mycareersfuture.gov.sg/v2/search?limit=50&page=0", method="POST",
                     json_body={"search": query, "sortBy": ["new_posting_date"]})
    out = []
    for j in (j for j in found.get("results") or [] if isinstance(j, dict)):
        meta = j.get("metadata") if isinstance(j.get("metadata"), dict) else {}
        company = j.get("hiringCompany") or j.get("postedCompany") or {}
        overseas = (j.get("address") or {}).get("overseasCountry") if isinstance(j.get("address"), dict) else None
        job = row(j.get("title"), meta.get("jobDetailsUrl"), overseas or "Singapore", day(meta.get("newPostingDate")), False)
        if job:
            out.append({**job, "company": text(company.get("name")) if isinstance(company, dict) else ""})
    return out


def _python_org(query):
    out = []
    for item in (n for n in get_xml("https://www.python.org/jobs/feed/rss/").iter() if local(n.tag) == "item"):
        title, _, company = child(item, "title").rpartition(", ")
        where = text(child(item, "description").split("\n", 1)[0])
        job = row(title or company, child(item, "link"), where, day(child(item, "pubDate")), remote("", where))
        if job:
            out.append({**job, "company": text(company) if title else ""})
    return out


def _named(company, job):
    """One listed job with its employer's name; nothing when the job had no title or link."""
    return [{**job, "company": text(company)[:80]}] if job else []


def _amazon(query):
    found = get_json("https://www.amazon.jobs/en/search.json?" + urlencode({"base_query": query, "result_limit": 20, "sort": "recent"}), max_seconds=20)
    out = []
    for j in dicts(found.get("jobs")):
        try:
            on = datetime.strptime(" ".join(str(j.get("posted_date")).split()), "%B %d, %Y").date().isoformat()
        except ValueError:
            on = ""
        out += _named(j.get("company_name") or "Amazon", row(j.get("title"), "https://www.amazon.jobs" + str(j.get("job_path") or ""),
                                                              j.get("normalized_location") or j.get("location"), on))
    return out


def _google(query):
    wanted, out = _role_tokens(query), []  # one public file of every opening (16 MB), so it is filtered here
    for j in get_xml("https://www.google.com/about/careers/applications/jobs/feed.xml", max_bytes=30_000_000, max_seconds=30).iter("job"):
        if _role_tokens(child(j, "title")) & wanted:
            spots = [place(child(loc, "city"), child(loc, "state"), child(loc, "country")) for loc in j.iter("location")]
            out += _named(child(j, "employer") or "Google", row(
                child(j, "title"), f"https://www.google.com/about/careers/applications/jobs/results/{ids(child(j, 'jobid'))}",
                "; ".join(spots[:3]), day(child(j, "published")), child(j, "isRemote") == "Yes"))
    return out


def _ibm(query):
    found = get_json("https://www-api.ibm.com/search/api/v2", method="POST", json_body={
        "appId": "careers", "scopes": ["careers2"], "size": 50, "from": 0, "lang": "zz", "localeSelector": {}, "sm": {"query": query, "lang": "zz"},
        "query": {"bool": {"must": [{"simple_query_string": {"query": query, "fields": ["title"]}}]}},
        "_source": ["title", "url", "dcdate", "field_keyword_05", "field_keyword_17", "field_keyword_19"]})
    return [x for hit in dicts(sub(found.get("hits")).get("hits")) for j in [sub(hit.get("_source"))] for x in _named("IBM", row(
        j.get("title"), j.get("url"), place(j.get("field_keyword_19"), j.get("field_keyword_05")), day(j.get("dcdate")), remote(j.get("field_keyword_17"))))]


def _epam(query):
    found = get_json("https://careers.epam.com/api/jobs/v2/search/careers-i18n?" + urlencode({"q": query, "size": 50, "from": 0, "lang": "en"}))
    return [x for j in dicts(sub(found.get("data")).get("jobs")) for x in _named("EPAM", row(
        j.get("name"), "https://careers.epam.com" + str(sub(j.get("seo")).get("url") or "/"),
        "; ".join(place(c.get("name"), sub(c.get("country")).get("name")) for c in dicts(j.get("city"))[:3])
        or "; ".join(text(c.get("name")) for c in dicts(j.get("country"))[:3]), day(j.get("created_at"))))]


def _tiktok(query):
    found = get_json("https://api.lifeattiktok.com/api/v1/public/supplier/search/job/posts", method="POST", headers={"website-path": "tiktok"}, json_body={
        "keyword": query, "limit": 50, "offset": 0, "recruitment_id_list": [], "job_category_id_list": [], "subject_id_list": [], "location_code_list": []})
    out = []
    for j in dicts(sub(found.get("data")).get("job_post_list")):
        city = sub(j.get("city_info"))
        region = sub(city.get("parent"))
        out += _named("TikTok", row(j.get("title"), f"https://lifeattiktok.com/search/{ids(j.get('id'))}",
                                    place(city.get("en_name"), region.get("en_name"), sub(region.get("parent")).get("en_name"))))
    return out


def _remote_com(query):
    return [x for j in dicts(get_json("https://apply.remote.com/api/public/jobs").get("jobs")) for x in _named("Remote", row(
        j.get("title"), f"https://apply.remote.com/jobs/{ids(j.get('public_id'))}", j.get("location"), day(j.get("opened_at")), remote(j.get("workplace"))))]


def _microsoft(query):
    return [{**job, "company": "Microsoft"} for job in eightfold("apply.careers.microsoft.com/microsoft.com", query=query)]


def _netflix(query):
    return [{**job, "company": "Netflix"} for job in eightfold("explore.jobs.netflix.net/netflix.com", query=query)]


def _internshala(query):
    slug = quote(re.sub(r"[^a-z0-9]+", "-", query.casefold()).strip("-"))
    soup = BeautifulSoup(str(get_json(f"https://internshala.com/jobs_ajax/{slug}-jobs/page-1").get("internship_list_html") or ""), "html.parser")
    out = []
    for card in soup.select(".individual_internship"):
        link, company, where = card.select_one("a.job-title-href"), card.select_one(".company-name"), card.select_one(".locations")
        if link:
            spot = where.get_text(" ") if where else ""
            out += _named(company.get_text(" ") if company else "", row(link.get_text(" "), "https://internshala.com" + str(link.get("href") or ""),
                                                                       place(spot, "India"), "", bool(re.search(r"work from home", spot, re.I))))
    return out


def _a16z(query):
    return [x for j in dicts(get_json("https://speedrun-talent-network.com/api/v1/jobs?" + urlencode({"q": query, "per_page": 50})).get("jobs"))
            for x in _named(j.get("company"), row(j.get("title"), j.get("url"), j.get("location"), day(j.get("published_at")), j.get("remote") is True))]


def _title_at(url, always_remote=True):
    """Feeds whose titles read "Role at Company"."""
    out = []
    for item in (n for n in get_xml(url).iter() if local(n.tag) == "item"):
        title, _, company = html.unescape(child(item, "title")).rpartition(" at ")
        out += _named(company if title else "", row(title or company, child(item, "link"), "Anywhere" if always_remote else "", day(child(item, "pubDate")),
                                                     always_remote or remote("", child(item, "description")[-200:])))
    return out


def _jobspresso(query):
    out = []
    for item in (n for n in get_xml("https://jobspresso.co/feed/job_feed/").iter() if local(n.tag) == "item"):
        company, _, where = text(re.sub(r"<br\s*/?>", "|", child(item, "creator"))).partition("|")
        out += _named(company, row(child(item, "title"), child(item, "link"), where.replace("⚲", "") or "Anywhere", day(child(item, "pubDate")), True))
    return out


def _arbeitsagentur(query):
    found = get_json("https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs?" + urlencode({"was": query, "size": 50}),
                     headers={"X-API-Key": "jobboerse-jobsuche"})  # the public id its own website sends, not a secret
    out = []
    for j in dicts(found.get("ergebnisliste")):
        spots = [sub(loc.get("adresse")) for loc in dicts(j.get("stellenlokationen"))]
        out += _named(j.get("firma"), row(j.get("stellenangebotsTitel"), f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ids(j.get('referenznummer'))}",
                                          place(spots[0].get("ort"), "Germany") if spots else "Germany", day(j.get("datumErsteVeroeffentlichung"))))
    return out


def _nofluffjobs(query):
    found = get_json("https://nofluffjobs.com/api/search/posting?region=pl&salaryCurrency=PLN&salaryPeriod=month&pageSize=20", method="POST",
                     json_body={"rawSearch": query, "pageSize": 20, "withSalaryMatch": True}, max_seconds=20)
    return [x for j in dicts(found.get("postings")) for x in _named(j.get("name"), row(
        j.get("title"), f"https://nofluffjobs.com/pl/job/{ids(j.get('url'))}",
        "; ".join(place(p.get("city"), sub(p.get("country")).get("name")) for p in dicts(sub(j.get("location")).get("places"))[:3]),
        day(j.get("posted")), j.get("fullyRemote") is True))]


def _justjoin(query):
    found = get_json("https://justjoin.it/api/candidate-api/offers?" + urlencode({"itemsCount": 50, "keywords[]": query}))
    return [x for j in dicts(found.get("data")) for x in _named(j.get("companyName"), row(
        j.get("title"), f"https://justjoin.it/job-offer/{ids(j.get('slug'))}", place(j.get("city"), "Poland"),
        day(j.get("lastPublishedAt") or j.get("publishedAt")), remote(j.get("workplaceType"))))]


def _landingjobs(query):
    found = get_json("https://landing.jobs/api/v1/jobs?limit=50&offset=0")
    return [x for j in dicts(found) for x in _named(str(j.get("url") or "").split("/at/")[-1].split("/")[0].replace("-", " ").title(), row(
        j.get("title"), j.get("url"), "; ".join(place(loc.get("city"), loc.get("country_code")) for loc in dicts(j.get("locations"))[:3]),
        day(j.get("published_at")), j.get("remote") is True))]


def _thehub(query):
    found = get_json("https://thehub.io/api/v2/jobsandfeatured?" + urlencode({"search": query, "page": 1}))
    return [x for j in dicts(sub(found.get("jobs")).get("docs")) for x in _named(sub(j.get("company")).get("name"), row(
        j.get("title"), f"https://thehub.io/jobs/{ids(j.get('id'))}", sub(j.get("location")).get("address") or j.get("countryCode"), day(j.get("publishedAt")),
        j.get("isRemote") is True))]


def _remotli(query):
    found = dicts(get_json("https://remotli.ch/api/v1/jobs?page=1&limit=50&remote=all").get("jobs"))
    return [x for j in found for x in _named(sub(j.get("companies")).get("name"), row(
        sub(j.get("jobs")).get("title"), f"https://remotli.ch/jobs/{ids(sub(j.get('jobs')).get('slug'))}", place(sub(j.get("jobs")).get("location"), "Switzerland"),
        day(sub(j.get("jobs")).get("publishedAt")), sub(j.get("jobs")).get("workMode") == "remote"))]


def _platsbanken(query):
    found = get_json("https://jobsearch.api.jobtechdev.se/search?" + urlencode({"q": query, "limit": 50}), max_seconds=20,
                     headers={"X-Fields": "hits{headline,webpage_url,employer{name},workplace_address{municipality},publication_date}"})
    return [x for j in dicts(found.get("hits")) for x in _named(sub(j.get("employer")).get("name"), row(
        j.get("headline"), j.get("webpage_url"), place(sub(j.get("workplace_address")).get("municipality"), "Sweden"), day(j.get("publication_date"))))]


def _itjobs(query):
    out = []
    for item in (n for n in get_xml("https://feeds.itjobs.pt/feed/emprego?limit=50").iter() if local(n.tag) == "item"):
        facts = dict(part.split(":", 1) for part in re.split(r"<br\s*/?>", child(item, "description")) if ":" in part)
        facts = {key.strip(): value.strip() for key, value in facts.items()}
        out += _named(facts.get("Empresa"), row(child(item, "title"), child(item, "link"), place(facts.get("Localidade"), "Portugal"), day(child(item, "pubDate")),
                                                facts.get("Modelo de trabalho", "").casefold() == "remoto"))
    return out


def _getonbrd(query):
    found = get_json("https://www.getonbrd.com/api/v0/search/jobs?" + urlencode({"query": query, "per_page": 50, "expand": '["company"]'}))
    out = []
    for j in dicts(found.get("data")):
        facts = sub(j.get("attributes"))
        company = sub(sub(sub(facts.get("company")).get("data")).get("attributes"))
        made = facts.get("published_at")
        out += _named(company.get("name"), row(facts.get("title"), sub(j.get("links")).get("public_url"), company.get("country"),
                                              day(made * 1000) if isinstance(made, (int, float)) else "", facts.get("remote") is True))
    return out


def _higheredjobs(query):
    out = []
    for item in (n for n in get_xml("https://www.higheredjobs.com/rss/categoryFeed.cfm?catID=68").iter() if local(n.tag) == "item"):
        employer, _, where = child(item, "description").rpartition(" (")
        out += _named(employer, row(child(item, "title"), child(item, "link"), where.rstrip(")"), day(re.sub(r" E[SD]T$", " -0500", child(item, "pubDate")))))
    return out


def _kalibrr(query):
    found = get_json("https://www.kalibrr.com/kjs/job_board/search?" + urlencode({"limit": 50, "offset": 0, "text": query}))
    out = []
    for j in dicts(found.get("jobs")):
        where = sub(sub(j.get("google_location")).get("address_components"))
        out += _named(j.get("company_name"), row(j.get("name"), f"https://www.kalibrr.com/c/{ids(sub(j.get('company')).get('code') or '-')}/jobs/{ids(j.get('id'))}/{ids(j.get('slug') or 'job')}",
                                                 place(where.get("city"), where.get("country")), day(j.get("activation_date")), j.get("is_work_from_home") is True))
    return out


def _yourator(query):
    found = get_json("https://www.yourator.co/api/v4/jobs?" + urlencode({"page": 1, "term[]": query}))
    return [x for j in dicts(sub(found.get("payload")).get("jobs")) for x in _named(sub(j.get("company")).get("brand"), row(
        j.get("name"), "https://www.yourator.co" + str(j.get("path") or "/"), place(j.get("location"), "Taiwan")))]


# area -> the sites read for it. "world" is what a search reads unless the owner picks another.
def _solidjobs(query):
    found = get_json("https://solid.jobs/public-api/offers/it?campaign=jobs")  # the feed asks each reader for a campaign word
    return [x for j in dicts(found.get("jobs")) for x in _named(j.get("company"), row(
        j.get("title"), j.get("url"), place(", ".join(map(str, (j.get("locations") or [])[:3])), "Poland"), day(j.get("validFrom")), j.get("isRemote") is True))]


def _manfred(query):
    return [x for j in dicts(get_json("https://www.getmanfred.com/api/v2/public/offers?lang=EN")) if j.get("status") == "ACTIVE"
            for x in _named(sub(j.get("company")).get("name"), row(
                j.get("position"), f"https://www.getmanfred.com/ofertas-empleo/{ids(j.get('id'))}/{ids(j.get('slug'))}",
                "; ".join(map(str, (j.get("locations") or [])[:3])), day(j.get("updatedAt")), j.get("remotePercentage") == 100))]


def _gupy(query):
    found = get_json("https://portal.gupy.io/api/job-search/jobs?" + urlencode({"jobName": query, "limit": 50, "offset": 0}))
    return [x for j in dicts(found.get("data")) for x in _named(j.get("careerPageName"), row(
        j.get("name"), j.get("jobUrl"), place(j.get("city"), j.get("state"), "Brazil"), day(j.get("publishedDate")), remote(j.get("workplaceType"))))]


AREAS = {
    "world": (
        ("Hacker News: Who is hiring", _hn), ("Himalayas", _himalayas), ("Jobicy", _jobicy), ("Working Nomads", _working_nomads),
        ("We Work Remotely", _we_work_remotely), ("4 Day Week", _four_day_week), ("Python.org jobs", _python_org), ("Internshala (India)", _internshala),
        ("a16z speedrun talent", _a16z), ("Startup Jobs", lambda query: _title_at("https://startup.jobs/feeds/jobs", False)),
        ("NoDesk", lambda query: _title_at("https://nodesk.co/remote-jobs/index.xml")), ("Jobspresso", _jobspresso),
        ("Cryptocurrency Jobs", lambda query: _title_at("https://cryptocurrencyjobs.co/index.xml"))),
    "companies": (("Amazon", _amazon), ("Google", _google), ("IBM", _ibm), ("Microsoft", _microsoft), ("Netflix", _netflix),
                  ("EPAM", _epam), ("TikTok", _tiktok), ("Remote", _remote_com)),
    "europe": (("Arbeitsagentur (Germany)", _arbeitsagentur), ("No Fluff Jobs (Poland)", _nofluffjobs), ("Just Join IT (Poland)", _justjoin),
               ("Landing.jobs (Portugal)", _landingjobs), ("The Hub (Nordics)", _thehub), ("Remotli (Switzerland)", _remotli),
               ("Platsbanken (Sweden)", _platsbanken), ("ITJobs (Portugal)", _itjobs), ("SOLID.Jobs (Poland)", _solidjobs),
               ("getManfred (Spain)", _manfred)),
    "americas": (("Get on Board (Latin America)", _getonbrd), ("HigherEdJobs (US)", _higheredjobs), ("Gupy (Brazil)", _gupy)),
    "asia": (("MyCareersFuture (Singapore)", _mycareersfuture), ("Kalibrr (Philippines, Indonesia)", _kalibrr), ("Yourator (Taiwan)", _yourator)),
}


def search_links(query: str) -> list:
    """Sites that refuse automated readers: the owner opens the search."""
    slug = quote(re.sub(r"\s+", "-", query.strip().casefold()))
    return [{"site": "Naukri (India)", "url": f"https://www.naukri.com/{slug}-jobs"},
            {"site": "Instahyre (India)", "url": "https://www.instahyre.com/search-jobs/"},
            {"site": "SEEK (Australia)", "url": f"https://www.seek.com.au/{slug}-jobs"},
            {"site": "Jobstreet (Southeast Asia)", "url": f"https://www.jobstreet.com/{slug}-jobs"},
            {"site": "Apple", "url": "https://jobs.apple.com/en-us/search?" + urlencode({"search": query, "sort": "newest"})},
            {"site": "Job Bank (Canada)", "url": "https://www.jobbank.gc.ca/jobsearch/jobsearch?" + urlencode({"searchstring": query})},
            {"site": "The Muse", "url": "https://www.themuse.com/search?" + urlencode({"keyword": query})}]


def search(targets: list, typed: str = "", *, remote_only: bool = False, days: int = 0, area: str = "world", scanners=None) -> dict:
    """Jobs on the scanned sites whose title shares a word with the typed words or a target role."""
    query = " ".join(str(typed or "").split())[:80] or (str(targets[0]) if targets else "")
    if len(query) < 2:
        raise ValueError("Type a role to search for, or save your target roles first.")
    if scanners is None and area not in AREAS:
        raise ValueError("Choose where to look from the list.")
    wanted = _role_tokens(query) | (set().union(*[_role_tokens(t) for t in targets]) if targets and not typed else set())
    since = (timezone.localdate() - timedelta(days=days)).isoformat() if days else ""
    roles, failed, seen = [], [], set()

    limit = public_http.total_deadline.get()

    def read(site):
        public_http.total_deadline.set(limit)  # a pool thread does not see the page's own time limit
        try:
            return site[1](query)
        except (public_http.PublicHTTPError, ValueError, AttributeError, TypeError, KeyError, IndexError):
            return None
    sites = scanners or AREAS[area]
    with ThreadPoolExecutor(8) as pool:  # each site is one or two short waits; no database work happens in here
        answers = list(pool.map(read, sites))
    for (name, _), jobs in zip(sites, answers):
        if jobs is None:
            failed.append(name)
            continue
        for job in jobs:
            if job["url"] not in seen and _role_tokens(job["title"]) & wanted and (not remote_only or job["remote"]) \
                    and (not since or job["posted"] >= since):
                seen.add(job["url"])
                roles.append({**job, "source": name})
    roles.sort(key=lambda job: job["posted"], reverse=True)
    return {"query": query, "roles": roles[:LIMIT], "more": max(0, len(roles) - LIMIT), "failed": failed,
            "links": search_links(query), "filters": {"remote": remote_only, "days": days}, "places": places(roles),
            "basis": "Read now from each site's free public job API or feed. Only the role words are sent."}
