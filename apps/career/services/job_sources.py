"""Open jobs on a company's own job board, for every system in the Career Ops employer registry (owner 2026-12-18).

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commits fc4f62aa, 7e3cf45b and 3669d390, MIT License,
Copyright (c) 2026 Santiago Fernández de Valderrama): the endpoints, fields and quirks of providers/*.mjs for the 29 systems the
registry names, plus Dayforce, 57 more whose link the owner can paste (Keka, Darwinbox, RippleHire, TurboHire, Gem, Eightfold, UKG,
Taleo, iCIMS, Jobvite and others) and a general careers-page reader (sitemap.mjs, _json-ld.mjs). No upstream code is copied. Each reader returns the board's first pages only (ALFRED lists
roles, it does not mirror boards). Free public JSON, RSS, Atom and XML come first; where a system has no free list API
(Paylocity, JazzHR, SAP SuccessFactors, Avature, PageUp, Zoho Recruit, every system in PAGES, and the first step of JOIN,
ApplicantPro, Cornerstone, Taleo and others) the page is read only if its robots.txt allows ALFRED (listed in alfred_ai.services.data_sources.PUBLIC_PAGE_READS).
Workday (a bot check), Dayforce (a cookie-bound session) and Darwinbox (it refuses readers) come as links.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone as dt_timezone
from urllib.parse import quote, urljoin, urlparse
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from alfred_ai.services import public_http

USER_AGENT = "ALFRED career tools (local, personal use)"
ROBOTS_AGENT = "AlfredAI"
JSON = ("application/json",)
XML = ("application/xml", "text/xml", "application/rss+xml", "application/atom+xml")
PAGE = ("text/html",)
MAX_PAGES = 5
BIG = 16_000_000


class BoardUnavailable(public_http.PublicHTTPError):
    pass


# ---- shared helpers -------------------------------------------------------------------------------------------------

def day(value) -> str:
    """A posting date as YYYY-MM-DD from epoch milliseconds, ISO text or US M/D/YYYY; "" when unknown."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        try:
            return datetime.fromtimestamp(value / 1000, tz=dt_timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return ""
    text = str(value or "").strip()
    us = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4}).*", text)
    if us:
        try:
            return datetime(int(us[3]), int(us[1]), int(us[2])).date().isoformat()
        except ValueError:
            return ""
    european = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if european:
        text = f"{european[3]}-{european[2]:0>2}-{european[1]:0>2}"
    try:  # RSS pubDate, "Mon, 15 Dec 2026 10:00:00 +0000" or "... GMT"
        return datetime.strptime(re.sub(r"\s(GMT|UTC|UT|Z)$", " +0000", text)[:31], "%a, %d %b %Y %H:%M:%S %z").date().isoformat()
    except ValueError:
        pass
    return text[:10] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text[:10]) else ""


def remote(workplace, place="") -> bool:
    """Career Ops' rule: a stated workplace type wins over a remote flag or the word in the location."""
    workplace = str(workplace or "").strip().casefold()
    return workplace == "remote" if workplace else bool(re.search(r"\bremote\b", str(place or ""), re.I))


def text(value) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).split())


def place(*parts) -> str:
    return ", ".join(dict.fromkeys(p for p in (text(x) for x in parts) if p))


def row(title, url, location="", posted="", is_remote=False) -> dict | None:
    title, link = text(title)[:200], public_http.normalized_link(str(url or ""))
    if not title or not link:
        return None
    return {"title": title, "url": link, "location": text(location)[:120], "posted": posted or "", "remote": bool(is_remote)}


def rows(items) -> list:
    return [item for item in items if item]


def get(url, *, kinds=JSON, method="GET", max_bytes=BIG, **kwargs):
    headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
    return public_http.request(method, url, headers=headers, content_types=kinds, max_bytes=max_bytes, **kwargs)


def get_json(url, **kwargs):
    try:
        return get(url, **kwargs).json()
    except ValueError:
        raise BoardUnavailable("api_error") from None


def get_xml(url, **kwargs):
    body = get(url, kinds=XML, **kwargs).content
    if b"<!DOCTYPE" in body[:2000].upper() or b"<!ENTITY" in body.upper():
        raise BoardUnavailable("api_error")  # no DTDs, so no entity expansion
    try:
        return ElementTree.fromstring(body)
    except ElementTree.ParseError:
        raise BoardUnavailable("api_error") from None


def get_page(url) -> str:
    """A job site's own page, only when it has no free API and its robots.txt allows ALFRED."""
    if not public_http.robots_txt_allows(url, ROBOTS_AGENT, headers={"User-Agent": USER_AGENT}):
        raise BoardUnavailable("robots_disallowed")
    return get(url, kinds=PAGE).content.decode("utf-8", "replace")


def local(tag) -> str:
    return tag.rsplit("}", 1)[-1]


def child(node, name) -> str:
    found = next((c for c in node if local(c.tag) == name), None)
    return (found.text or "").strip() if found is not None else ""


def label(value) -> str:
    """A slug or host part checked before it goes into a URL."""
    value = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", value) or ".." in value:
        raise BoardUnavailable("api_error")
    return value


def paged(fetch, size):
    """Pages 0.. of `size` rows until a short page, at most MAX_PAGES."""
    found = []
    for page in range(MAX_PAGES):
        batch = fetch(page)
        found += batch
        if len(batch) < size:
            break
    return found


def places(roles: list, limit: int = 12) -> list:
    """Where the roles are, in place of the Career Ops map: remote, else the last part of the location (usually the country)."""
    counts = {}
    for job in roles:
        where = "Remote" if job.get("remote") else (str(job.get("location") or "").split(",")[-1].strip() or "Not stated")
        counts[where] = counts.get(where, 0) + 1
    return [{"place": where, "count": count} for where, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


# ---- the three original boards --------------------------------------------------------------------------------------

def greenhouse(board, extra=""):
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{label(board)}/jobs")
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise BoardUnavailable("api_error")
    return rows(row(j.get("title"), j.get("absolute_url"), (j.get("location") or {}).get("name") if isinstance(j.get("location"), dict) else "",
                    day(j.get("first_published") or j.get("updated_at")),
                    remote("", (j.get("location") or {}).get("name") if isinstance(j.get("location"), dict) else ""))
                for j in jobs if isinstance(j, dict))


def lever(board, extra=""):
    data = get_json(f"https://api.{'eu.' if extra == 'eu' else ''}lever.co/v0/postings/{label(board)}?mode=json")
    if not isinstance(data, list):
        raise BoardUnavailable("api_error")
    out = []
    for j in (j for j in data if isinstance(j, dict)):
        where = (j.get("categories") or {}).get("location") if isinstance(j.get("categories"), dict) else ""
        out.append(row(j.get("text"), j.get("hostedUrl"), where, day(j.get("createdAt")), remote(j.get("workplaceType"), where)))
    return rows(out)


def ashby(board, extra=""):
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{label(board)}")
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise BoardUnavailable("api_error")
    return rows(row(j.get("title"), j.get("jobUrl"), j.get("location"), day(j.get("publishedAt")),
                    remote(j.get("workplaceType"), "Remote" if j.get("isRemote") is True else j.get("location")))
                for j in jobs if isinstance(j, dict))


# ---- public JSON APIs -----------------------------------------------------------------------------------------------

def smartrecruiters(board, extra=""):
    company = label(board)

    def page(n):
        data = get_json(f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100&offset={n * 100}&status=PUBLIC")
        items = data.get("content") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardUnavailable("api_error")
        out = []
        for j in (j for j in items if isinstance(j, dict) and j.get("id")):
            loc = j.get("location") if isinstance(j.get("location"), dict) else {}
            work = "hybrid" if loc.get("hybrid") is True else "remote" if loc.get("remote") is True else "onsite" if loc.get("remote") is False else ""
            out.append(row(j.get("name"), f"https://jobs.smartrecruiters.com/{company}/{quote(str(j['id']), safe='')}",
                           loc.get("fullLocation") or place(loc.get("city"), loc.get("region"), loc.get("country")),
                           day(j.get("releasedDate")), remote(work)))
        return rows(out)
    return paged(page, 100)


def workable(board, extra=""):
    data = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{label(board)}")
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise BoardUnavailable("api_error")
    seen, out = set(), []
    for j in (j for j in jobs if isinstance(j, dict)):
        found = row(j.get("title"), j.get("shortlink") or j.get("url"), place(j.get("city"), j.get("state"), j.get("country")),
                    day(j.get("published_on") or j.get("created_at")), j.get("telecommuting") is True)
        if found and found["url"] not in seen:  # one posting per location in the widget
            seen.add(found["url"])
            out.append(found)
    return out


def recruitee(board, extra=""):
    data = get_json(f"https://{label(board)}.recruitee.com/api/offers/")
    offers = data.get("offers") if isinstance(data, dict) else None
    if not isinstance(offers, list):
        raise BoardUnavailable("api_error")
    return rows(row(j.get("title"), j.get("careers_url") or j.get("url"), j.get("location") or place(j.get("city"), j.get("country")),
                    day(j.get("published_at")), j.get("remote") is True) for j in offers if isinstance(j, dict))


def breezy(board, extra=""):
    data = get_json(f"https://{label(board)}.breezy.hr/json")
    if not isinstance(data, list):
        raise BoardUnavailable("api_error")
    out = []
    for j in (j for j in data if isinstance(j, dict)):
        loc = j.get("location") if isinstance(j.get("location"), dict) else {}
        country = loc.get("country", {}).get("name") if isinstance(loc.get("country"), dict) else ""
        out.append(row(j.get("name"), j.get("url"), loc.get("name") or place(loc.get("city"), loc.get("state"), country),
                       day(j.get("published_date")), loc.get("is_remote") is True))
    return rows(out)


def pinpoint(board, extra=""):
    data = get_json(f"https://{label(board)}.pinpointhq.com/postings.json")
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise BoardUnavailable("api_error")
    out = []
    for j in (j for j in items if isinstance(j, dict)):
        loc = j.get("location") if isinstance(j.get("location"), dict) else {}
        where = loc.get("name") or place(loc.get("city"), loc.get("province"))
        out.append(row(j.get("title"), j.get("url"), where, "", remote(j.get("workplace_type"), where)))
    return rows(out)


def rippling(board, extra=""):
    slug = label(board)

    def page(n):
        data = get_json(f"https://ats.rippling.com/api/v2/board/{slug}/jobs?page={n}&pageSize=100")
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardUnavailable("api_error")
        out = []
        for j in (j for j in items if isinstance(j, dict)):
            locs = [loc for loc in j.get("locations") or [] if isinstance(loc, dict)]
            out.append(row(j.get("name"), j.get("url"), " · ".join(text(loc.get("name")) for loc in locs if loc.get("name")), "",
                           any(str(loc.get("workplaceType", "")).upper() == "REMOTE" for loc in locs)))
        return rows(out)
    return paged(page, 100)


def taleez(board, extra=""):
    data = get_json(f"https://{label(board)}.taleez.com/api/careez")
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise BoardUnavailable("api_error")
    out = []
    for j in (j for j in jobs if isinstance(j, dict) and j.get("slug")):
        loc = j.get("location") if isinstance(j.get("location"), dict) else {}
        out.append(row(j.get("label"), f"https://taleez.com/apply/{quote(str(j['slug']), safe='')}",
                       place(loc.get("city"), loc.get("country")) if loc else j.get("location"),
                       day(j.get("creationDate") or j.get("publishDate")), j.get("remote") is True))
    return rows(out)


def clearcompany(board, extra=""):
    site = board if re.fullmatch(r"[0-9a-f-]{36}", str(board)) else label("")

    def page(n):
        data = get_json(f"https://careers-api.clearcompany.com/v1/{site}?pageIndex={n}&pageSize=100")
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardUnavailable("api_error")
        out = []
        for j in (j for j in items if isinstance(j, dict) and "@" not in str(j.get("applyLink") or "")):
            locs = [loc for loc in j.get("locations") or [] if isinstance(loc, dict)]
            out.append(row(j.get("positionTitle"), j.get("applyLink"),
                           " · ".join(place(loc.get("city"), loc.get("subdivision"), loc.get("country")) for loc in locs) or j.get("location"),
                           day(j.get("postedDate") or j.get("openDate")), any(loc.get("isRemote") is True for loc in locs)))
        return rows(out)
    return paged(page, 100)


def oraclecloud(board, extra=""):
    host, _, site = str(board).partition("/")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.oraclecloud\d{0,2}\.com", host) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", site):
        raise BoardUnavailable("api_error")
    data = get_json(f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
                    f"&expand=requisitionList.workLocation&finder=findReqs;siteNumber={site},limit=100,sortBy=POSTING_DATES_DESC&limit=100")
    items = data.get("items") if isinstance(data, dict) else None
    reqs = items[0].get("requisitionList") if isinstance(items, list) and items and isinstance(items[0], dict) else None
    if not isinstance(reqs, list):
        raise BoardUnavailable("api_error")
    return rows(row(j.get("Title"), f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{quote(str(j.get('Id')), safe='')}",
                    j.get("PrimaryLocation"), day(j.get("PostedDate")), remote(str(j.get("WorkplaceTypeCode") or "").replace("ORA_", "").split("_")[0]))
                for j in reqs if isinstance(j, dict) and j.get("Id"))


def adp_myjobs(board, extra=""):
    site = label(board)
    info = get_json(f"https://myjobs.adp.com/public/staffing/v1/career-site/{site}")
    orgoid = str(info.get("orgoid") or "") if isinstance(info, dict) else ""
    if not re.fullmatch(r"[A-Za-z0-9]{6,40}", orgoid):
        raise BoardUnavailable("api_error")

    def page(n):
        data = get_json(f"https://myjobs.adp.com/public/staffing/v1/job-requisitions?rb=CareerSite&$top=100&$skip={n * 100}",
                        headers={"orgoid": orgoid, "Accept-Language": "en-US"})
        items = data.get("jobRequisitions") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardUnavailable("api_error")
        out = []
        for j in (j for j in items if isinstance(j, dict) and (j.get("reqId") or j.get("itemID"))):
            locs = [loc for loc in j.get("requisitionLocations") or [] if isinstance(loc, dict)]
            where = " · ".join(place((loc.get("address") or {}).get("cityName"), ((loc.get("address") or {}).get("countrySubdivisionLevel1") or {}).get("codeValue"))
                               for loc in locs if isinstance(loc.get("address"), dict))
            out.append(row(j.get("jobTitle") or j.get("requisitionTitle"),
                           f"https://myjobs.adp.com/{site}/cx/job-details?reqId={quote(str(j.get('reqId') or j['itemID']), safe='')}",
                           where, day(j.get("postingDate")), remote("", where)))
        return rows(out)
    return paged(page, 100)


# ---- feeds (RSS, Atom, XML) ------------------------------------------------------------------------------------------

def teamtailor(board, extra=""):
    feed = get_xml(f"https://{label(board)}.teamtailor.com/jobs.rss")
    out = []
    for item in (n for n in feed.iter() if local(n.tag) == "item"):
        cities = [place(child(loc, "city"), child(loc, "country")) for loc in item.iter() if local(loc.tag) == "location" and len(loc)]
        status = next((n.text for n in item.iter() if local(n.tag) == "remoteStatus"), "")
        out.append(row(child(item, "title"), child(item, "link"), " · ".join(c for c in cities if c), day(child(item, "pubDate")),
                       str(status or "").casefold() in {"fully", "remote"}))
    return rows(out)


def homerun(board, extra=""):
    feed = get_xml(f"https://feed.homerun.co/{label(board)}")
    out = []
    for entry in (n for n in feed if local(n.tag) == "entry"):
        link = next((n.get("href") for n in entry if local(n.tag) == "link" and n.get("rel", "alternate") == "alternate"), "")
        where = next((child(n, "name") for n in entry if local(n.tag) == "location"), "")
        out.append(row(child(entry, "title"), link, where, day(child(entry, "updated")), remote("", where)))
    return rows(out)


def personio(board, extra=""):
    host = f"{label(board)}.jobs.personio.{'com' if extra == 'com' else 'de'}"
    feed = get_xml(f"https://{host}/xml")
    out = []
    for position in (n for n in feed.iter() if local(n.tag) == "position"):
        ident = child(position, "id")
        if re.fullmatch(r"\d{1,12}", ident):
            where = child(position, "office")
            out.append(row(child(position, "name"), f"https://{host}/job/{ident}", where, day(child(position, "createdAt")), remote("", where)))
    return rows(out)


# ---- POST APIs --------------------------------------------------------------------------------------------------------

def workday(board, extra=""):
    """Workday boards sit behind a Cloudflare bot check that refuses automated readers. ALFRED does not get around bot
    checks, so a watched Workday company links to its careers page instead (careers_url)."""
    raise BoardUnavailable("link_only")


def phenom(board, extra=""):
    host = str(board).split("/")[0].lower()
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
        raise BoardUnavailable("api_error")
    origin = f"https://{host}"

    def page(n):
        data = get_json(f"{origin}/widgets", method="POST", json_body={
            "lang": "en_global", "deviceType": "desktop", "country": "global", "pageName": "search-results", "ddoKey": "refineSearch",
            "sortBy": "", "subsearch": "", "from": n * 100, "jobs": True, "counts": True, "all_fields": ["category", "country", "city"],
            "size": 100, "clearAll": False, "jdsource": "facets", "isSliderEnable": False, "keywords": "", "global": True, "selected_fields": {}})
        found = ((data.get("refineSearch") or {}).get("data") or {}).get("jobs") if isinstance(data, dict) else None
        if not isinstance(found, list):
            raise BoardUnavailable("api_error")
        out = []
        for j in (j for j in found if isinstance(j, dict) and j.get("jobId")):
            title = text(j.get("title"))
            slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
            where = j.get("location") or place(j.get("city"), j.get("country"))
            out.append(row(title, f"{origin}/global/en/job/{quote(str(j['jobId']), safe='')}/{slug}", where,
                           day(j.get("postedDate") or j.get("dateCreated")), remote("", where)))
        return rows(out)
    return paged(page, 100)


JOIN_QUERY = ("query PublicJobsList($input: PublicJobsQueryInput!) { publicJobs(input: $input) { items { id title createdAt "
              "workplaceType city { cityName countryName } country { name } } pageInfo { pageCount } } }")


def join(board, extra=""):
    slug = label(board)
    page_html = get_page(f"https://join.com/companies/{slug}")
    soup = BeautifulSoup(page_html, "html.parser")
    blob = soup.find("script", id="island-page-data") or soup.find("script", id="__NEXT_DATA__")
    try:
        data = json.loads(blob.string or "") if blob else {}
    except ValueError:
        data = {}
    company = next((found for found in (data.get("pageData", {}).get("company") if isinstance(data.get("pageData"), dict) else None,
                                        ((data.get("props") or {}).get("pageProps") or {}).get("pageData", {}).get("company")
                                        if isinstance(data.get("props"), dict) else None) if isinstance(found, dict)), {})
    if not isinstance(company.get("id"), int):
        raise BoardUnavailable("api_error")

    def page(n):
        reply = get_json("https://join.com/candidate-api/graphql", method="POST", json_body={
            "operationName": "PublicJobsList", "query": JOIN_QUERY,
            "variables": {"input": {"companyId": company["id"], "paginationPage": {"page": n + 1, "pageSize": 100}, "filters": {}}}})
        items = (((reply.get("data") or {}).get("publicJobs") or {}).get("items")) if isinstance(reply, dict) else None
        if not isinstance(items, list):
            raise BoardUnavailable("api_error")
        out = []
        for j in (j for j in items if isinstance(j, dict) and j.get("id")):
            city = j.get("city") if isinstance(j.get("city"), dict) else {}
            country = (j.get("country") or {}).get("name") if isinstance(j.get("country"), dict) else city.get("countryName")
            is_remote = j.get("workplaceType") == "REMOTE"
            out.append(row(j.get("title"), f"https://join.com/companies/{slug}/{quote(str(j['id']), safe='')}",
                           country if is_remote else place(city.get("cityName"), country), day(j.get("createdAt")), is_remote))
        return rows(out)
    return paged(page, 100)


def applicantpro(board, extra=""):
    origin = f"https://{label(board)}.applicantpro.com"
    match = re.search(r"(?<![A-Za-z0-9_])domainId[\"']?\s*[:=]\s*[\"']?(\d{1,10})", get_page(f"{origin}/jobs/"))
    if not match:
        raise BoardUnavailable("api_error")
    data = get_json(f"{origin}/core/jobs/{match[1]}?getParams=%7B%7D")
    jobs = (data.get("data") or {}).get("jobs") if isinstance(data, dict) and data.get("success") is not False else None
    if not isinstance(jobs, list):
        raise BoardUnavailable("api_error")
    return rows(row(j.get("title"), f"{origin}/jobs/{quote(str(j.get('id')), safe='')}", place(j.get("city"), j.get("abbreviation") or j.get("stateName")),
                    day(j.get("startDateRef")), remote("", j.get("jobLocation"))) for j in jobs if isinstance(j, dict) and j.get("id"))


def csod(board, extra=""):
    parts = str(board).split("/")
    if len(parts) != 3 or not re.fullmatch(r"\d{1,3}", parts[1]):
        raise BoardUnavailable("api_error")
    tenant, site, corp = label(parts[0]), parts[1], label(parts[2])
    origin = f"https://{tenant}.csod.com"
    home = f"{origin}/ux/ats/careersite/{site}/home?c={quote(corp)}"
    if not public_http.robots_txt_allows(home, ROBOTS_AGENT, headers={"User-Agent": USER_AGENT}):
        raise BoardUnavailable("robots_disallowed")
    reply = get(home, kinds=PAGE)
    token = re.search(r'"token"\s*:\s*"([A-Za-z0-9._-]{20,4000})"', reply.content.decode("utf-8", "replace"))
    if not token:
        raise BoardUnavailable("api_error")
    headers = {"Authorization": f"Bearer {token[1]}"}

    def page(n):
        data = get_json(f"{origin}/services/x/career-site/v1/search", method="POST", headers=headers, json_body={
            "careerSiteId": int(site), "careerSitePageId": int(site), "pageNumber": n + 1, "pageSize": 100, "cultureId": 1,
            "cultureName": "en-US", "searchText": "", "states": [], "countryCodes": [], "cities": [], "placeID": "", "radius": None,
            "postingsWithinDays": None, "customFieldCheckboxKeys": [], "customFieldDropdowns": [], "customFieldRadios": []})
        items = (data.get("data") or {}).get("requisitions") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardUnavailable("api_error")
        out = []
        for j in (j for j in items if isinstance(j, dict) and j.get("requisitionId")):
            where = " / ".join(place(loc.get("city"), loc.get("country")) for loc in j.get("locations") or [] if isinstance(loc, dict))
            out.append(row(j.get("displayJobTitle"), f"{origin}/ux/ats/careersite/{site}/home/requisition/{quote(str(j['requisitionId']), safe='')}?c={quote(corp)}",
                           where, day(j.get("postingEffectiveDate")), remote("", where)))
        return rows(out)
    return paged(page, 100)


def bamboohr(board, extra=""):
    origin = f"https://{label(board)}.bamboohr.com"
    data = get_json(f"{origin}/careers/list")
    items = data.get("result") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise BoardUnavailable("api_error")
    out = []
    for j in (j for j in items if isinstance(j, dict) and j.get("id") is not None):
        loc = j.get("atsLocation") if isinstance(j.get("atsLocation"), dict) else {}
        old = j.get("location") if isinstance(j.get("location"), dict) else {}
        where = place(loc.get("city") or old.get("city"), loc.get("state") or loc.get("province") or old.get("state"), loc.get("country"))
        out.append(row(j.get("jobOpeningName"), f"{origin}/careers/{quote(str(j['id']), safe='')}", where, "",
                       bool(j.get("isRemote")) or str(j.get("locationType")) == "1"))  # locationType "1" is remote
    return rows(out)


def hibob(board, extra=""):
    tenant = label(board)
    origin = f"https://{tenant}.careers.hibob.com"
    data = get_json(f"{origin}/api/job-ad", headers={"Accept": "application/json", "companyidentifier": tenant})
    items = data.get("jobAdDetails") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise BoardUnavailable("api_error")
    return rows(row(j.get("title"), f"{origin}/jobs/{quote(str(j['id']), safe='')}", place(j.get("site"), j.get("country")), "",
                    str(j.get("workspaceTypeId")) == "remote")
                for j in items if isinstance(j, dict) and j.get("id"))


ZOHO_DOMAINS = {"": "com", "com": "com", "eu": "eu", "in": "in", "ca": "ca", "au": "com.au", "jp": "jp", "sa": "sa"}


def zoho_recruit(board, extra=""):
    if extra not in ZOHO_DOMAINS:
        raise BoardUnavailable("api_error")
    origin = f"https://{label(board)}.zohorecruit.{ZOHO_DOMAINS[extra]}"
    page_html = get_page(f"{origin}/jobs/Careers")
    tag = next((t for t in re.findall(r"<input\b[^>]*>", page_html, re.I) if re.search(r"\sid\s*=\s*[\"']?jobs[\"'\s/>]", t, re.I)), "")
    value = re.search(r"\svalue\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", tag, re.I)
    try:
        items = json.loads(html.unescape(value[1] or value[2])) if value else None
    except ValueError:
        items = None
    if not isinstance(items, list):
        raise BoardUnavailable("api_error")
    out = []
    for j in (j for j in items if isinstance(j, dict) and j.get("id") and j.get("Is_Locked") is not True and j.get("Publish") is not False):
        out.append(row(j.get("Posting_Title") or j.get("Job_Opening_Name"), f"{origin}/jobs/Careers/{quote(str(j['id']), safe='')}",
                       place(j.get("City"), j.get("State"), j.get("Country")), day(j.get("Date_Opened")), j.get("Remote_Job") is True))
    return rows(out)


def dayforce(board, extra=""):
    """Dayforce's job search needs a session cookie bound to a CSRF token, and ALFRED's public reader never sends cookies.
    So a Dayforce board comes as a link to its careers page, as Workday does."""
    raise BoardUnavailable("link_only")

# ---- is a saved posting still open? (career-ops liveness-core.mjs, independently written) -------------------------------

CLOSED = re.compile(
    r"\b(?:job|position|posting|role|vacancy|opening|requisition)\b[^.!?\n]{0,80}?\b(?:is|was|has|have)(?:\s+been)?\s+(?:now\s+)?"
    r"(?:closed|filled|removed|withdrawn|expired)\b(?!-)(?!\s+(?:to|from|for)\b)"
    r"|\bno\s+longer\s+(?:available|accepting\s+(?:applications|candidates)|open)\b(?!\s+(?:in|to|for|on|via|through|remotely)\b)"
    r"|\bapplications?\s+(?:are\s+|is\s+)?(?:now\s+)?closed\b(?!\s+(?:to|for)\b)"
    r"|\bthis\s+(?:job|position|posting|vacancy)\s+(?:has\s+)?expired\b"
    r"|\b(?:job|position|posting|vacancy|page)\b[^.!?\n]{0,40}?\b(?:not\s+(?:be\s+)?found|(?:does\s+not|doesn['’]t|no\s+longer)\s+exists?)\b"
    r"|\b(?:could\s+not|couldn['’]t|cannot|can['’]t)\s+find\s+(?:this|that|the)\s+(?:job|position|posting|vacancy|page)\b", re.I)
APPLY = re.compile(r"\b(?:apply(?:\s+now|\s+for\s+this\s+(?:job|role|position))?|submit\s+(?:your\s+)?application)\b", re.I)


def still_open(url: str, saved: str = "") -> dict:
    """Read a saved posting's own page once: closed (gone, or it says so), open (live with an apply control) or unsure.

    `changed` lists saved sentences the live page no longer has (role-change-radar.mjs), only when most of them are still there:
    otherwise the page is a different layout, not an edited posting."""
    link = public_http.normalized_link(str(url or ""))
    if not link:
        return {"status": "unsure", "reason": "This job has no web link to check."}
    try:
        if not public_http.robots_txt_allows(link, ROBOTS_AGENT, headers={"User-Agent": USER_AGENT}):
            return {"status": "unsure", "reason": "This site does not allow automated reading. Open the link to check."}
        reply = get(link, kinds=PAGE, accepted_statuses=(200, 404, 410))
    except public_http.PublicHTTPError as exc:
        reason = {"redirect_blocked": "The link now sends you elsewhere, often a sign the posting closed. Open it to check.",
                  "authorization_failed": "The site refused automated reading. Open the link to check."}.get(
            exc.code, "The page could not be read just now. Try again later or open the link.")
        return {"status": "unsure", "reason": reason}
    if reply.status in (404, 410):
        return {"status": "closed", "reason": f"The page is gone (the site answered {reply.status})."}
    words = " ".join(BeautifulSoup(reply.content.decode("utf-8", "replace"), "html.parser").get_text(" ").split())
    closed = CLOSED.search(words)
    if closed:
        return {"status": "closed", "reason": "The page says the job is closed.", "quote": words[max(0, closed.start() - 40):closed.end() + 20]}
    flat = lambda value: re.sub(r"\W+", " ", value.casefold()).strip()
    live, lines = flat(words), [line.strip() for line in re.split(r"(?<=[.!?])\s+|\n+", str(saved or "")) if len(line.strip()) >= 40]
    gone = [line for line in lines if flat(line) not in live]
    changed = {"changed": [line[:200] for line in gone[:3]], "changed_count": len(gone)} if gone and len(gone) * 2 < len(lines) else {}
    if APPLY.search(words):
        return {"status": "open", "reason": "The page is live and shows a way to apply.", **changed}
    return {"status": "unsure", "reason": "The page is live but shows no apply button ALFRED can read. Open it to check.", **changed}


# ---- page reads (no free list API) -----------------------------------------------------------------------------------

def _anchors(page_html, base, pattern):
    soup = BeautifulSoup(page_html, "html.parser")
    seen, out = set(), []
    for anchor in soup.find_all("a", href=True):
        url = urljoin(base, anchor["href"]).split("#", 1)[0]
        if anchor.get_text(strip=True) and re.search(pattern, urlparse(url).path) and url not in seen and urlparse(url).hostname == urlparse(base).hostname:
            seen.add(url)
            out.append((anchor, url))
    return out


def paylocity(board, extra=""):
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", str(board)):
        raise BoardUnavailable("api_error")
    page_html = get_page(f"https://recruiting.paylocity.com/Recruiting/Jobs/All/{board}")
    match = re.search(r"window\.pageData\s*=\s*(\{.*?\});\s*(?:</script>|\n)", page_html, re.S)
    try:
        data = json.loads(match[1]) if match else None
    except ValueError:
        data = None
    jobs = data.get("Jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise BoardUnavailable("api_error")
    out = []
    for j in (j for j in jobs if isinstance(j, dict) and j.get("JobId") is not None and not j.get("IsInternal")):
        loc = j.get("JobLocation") if isinstance(j.get("JobLocation"), dict) else {}
        where = "" if j.get("ShouldDisplayLocation") is False else (j.get("LocationName") or place(loc.get("City"), loc.get("State")))
        out.append(row(j.get("JobTitle"), f"https://recruiting.paylocity.com/Recruiting/Jobs/Details/{quote(str(j['JobId']), safe='')}",
                       where, day(j.get("PublishedDate")), str(j.get("IndeedRemoteType")) in {"0", "2"}))
    return rows(out)


def jazzhr(board, extra=""):
    base = f"https://{label(board)}.applytojob.com/apply"
    out = []
    for anchor, url in _anchors(get_page(base), base, r"^/apply/[A-Za-z0-9]{6,}/"):
        card = anchor.find_parent(class_=re.compile("list-group-item"))
        where = card.find(class_=re.compile("location|fa-map-marker")) if card else None
        out.append(row(anchor.get_text(" "), url, where.get_text(" ") if where else "", ""))
    return rows(out)


def successfactors(board, extra=""):
    host, _, path = str(board).partition("/")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host) or not re.fullmatch(r"[A-Za-z0-9_/-]{0,80}", path):
        raise BoardUnavailable("api_error")
    base = f"https://{host}/{path + '/' if path else ''}"
    out = []
    for n in range(MAX_PAGES):
        soup = BeautifulSoup(get_page(f"{base}tile-search-results/?startrow={n * 25}"), "html.parser")
        tiles = soup.select("li.job-tile, li[data-focus-tile]") or soup.select(".job-tile")
        for tile in tiles:
            anchor = tile.select_one("a.jobTitle-link") or tile.find("a", href=True)
            where = tile.select_one("[class*=location]")
            if anchor:
                out.append(row(anchor.get_text(" "), urljoin(base, anchor.get("href", "")), where.get_text(" ") if where else "", ""))
        if len(tiles) < 25:
            break
    return rows(out)


def avature(board, extra=""):
    base = f"https://{label(board)}.avature.net/careers/SearchJobs"
    return rows(row(anchor.get_text(" "), url) for anchor, url in _anchors(get_page(base), base, r"/careers/(?:JobDetail|FolderDetail|Job-Description)/"))


def pageup(board, extra=""):
    parts = str(board).split("/")
    if len(parts) != 3 or not re.fullmatch(r"[1-9]\d{0,4}", parts[0]) or not re.fullmatch(r"[a-z0-9]{1,20}", parts[1]) \
            or not re.fullmatch(r"[a-z]{2}(-[a-z]{1,3})?", parts[2]):
        raise BoardUnavailable("api_error")
    base = f"https://careers.pageuppeople.com/{parts[0]}/{parts[1]}/{parts[2]}/listing/"
    out = []
    for anchor, url in _anchors(get_page(base), base, r"/job/\d+"):
        cells = anchor.find_parent("tr")
        where = cells.select_one(".location") if cells else None
        out.append(row(anchor.get_text(" "), url, where.get_text(" ") if where else ""))
    return rows(out)


# ---- systems outside the registry, read when their link is pasted (career-ops 7e3cf45b) ---------------------------------

def dicts(value) -> list:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def sub(value) -> dict:
    return value if isinstance(value, dict) else {}


def ids(value) -> str:
    return quote(str(value), safe="")


def keka(board, extra=""):
    origin = f"https://{label(board)}.keka.com"
    portal = re.search(r"/ats/documents/([0-9a-fA-F-]{36})/careerportal/", get_page(f"{origin}/careers"))  # the page names the job list's id
    if not portal:
        raise BoardUnavailable("api_error")
    return rows(row(j.get("title"), f"{origin}/careers/jobdetails/{ids(j.get('id'))}",
                    "; ".join(place(loc.get("city"), loc.get("countryName")) or text(loc.get("name")) for loc in dicts(j.get("jobLocations"))),
                    day(j.get("publishedOn"))) for j in dicts(get_json(f"{origin}/careers/api/embedjobs/default/active/{portal[1]}")))


def darwinbox(board, extra=""):
    """Darwinbox refuses automated readers (HTTP 403 from its job list), so its boards come as a link."""
    raise BoardUnavailable("link_only")


def ripplehire(board, extra=""):
    tenant, _, token = str(board).partition("/")
    origin, token = f"https://{label(tenant)}.ripplehire.com", label(token)

    def page(n):
        params = json.dumps({"page": n, "search": "*:*", "token": token, "source": "CAREERSITE", "pagesize": 50})
        return dicts(get_json(f"{origin}/candidate/candidatejobsearch", method="POST",
                              data={"careerSiteUrlParams": params, "lang": "en"}).get("jobVoList"))
    return rows(row(j.get("jobTitle"), f"{origin}/candidate/?token={token}&lang=en&source=CAREERSITE#detail/job/{ids(j.get('jobSeq'))}",
                    j.get("locations") if isinstance(j.get("locations"), str) else j.get("jobLocation")) for j in paged(page, 50))


def turbohire(board, extra=""):
    origin, api = f"https://{label(board)}.turbohire.co", "https://thapi.azurewebsites.net/api"
    token = sub(get_json(f"{api}/token/noauth", headers={"Origin": origin, "Referer": origin + "/"})).get("access_token")  # anonymous
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", token):
        raise BoardUnavailable("api_error")
    auth = {"Authorization": f"Bearer {token}"}
    org = str(sub(get_json(f"{api}/publicorganizations?accountName={board}", headers=auth)).get("OrgID"))
    found = get_json(f"{api}/careerpagev2/filteredjobs?orgId={label(org)}&pageType=0", method="POST", headers=auth, json_body={})
    out = []
    for j in dicts(sub(found).get("Result")):
        try:
            sites = json.loads(j.get("Location") or "[]")
        except (TypeError, ValueError):
            sites = [{"Address": j.get("Location")}]
        out.append(row(j.get("JobTitle") or j.get("Title"), f"{origin}/job/publicjobs/{ids(j.get('JobId') or j.get('Id'))}",
                       "; ".join(text(site.get("Address")) for site in dicts(sites)), day(j.get("PublishedDate"))))
    return rows(out)


def gem(board, extra=""):
    found = get_json(f"https://api.gem.com/job_board/v0/{label(board)}/job_posts/")
    return rows(row(j.get("title"), j.get("absolute_url"), sub(j.get("location")).get("name"), day(j.get("first_published_at")),
                    remote(j.get("location_type"))) for j in dicts(found))


def hirehive(board, extra=""):
    found = paged(lambda n: dicts(get_json(f"https://{label(board)}.hirehive.com/api/v2/jobs?page={n + 1}").get("items")), 30)
    return rows(row(j.get("title"), j.get("hosted_url"), place(j.get("location"), sub(j.get("country")).get("name")), day(j.get("published_date")),
                    remote("", j.get("location"))) for j in found)


def manatal(board, extra=""):
    found = paged(lambda n: dicts(get_json(
        f"https://api.manatal.com/open/v3/career-page/{label(board)}/jobs/?page={n + 1}&page_size=50").get("results")), 50)
    return rows(row(j.get("position_name"), f"https://www.careers-page.com/{board}/job/{ids(j.get('hash'))}",
                    j.get("location_display") or place(j.get("city"), j.get("country")), "", j.get("is_remote") is True) for j in found if j.get("hash"))


def traffit(board, extra=""):
    found = paged(lambda n: dicts(get_json(f"https://{label(board)}.traffit.com/public/an/list/?limit=50&offset={n * 50}").get("items")), 50)
    return rows(row(j.get("title") or j.get("name"), j.get("url"), place(sub(j.get("job_location")).get("locality"), sub(j.get("job_location")).get("country")),
                    day(j["validStart"] * 1000) if isinstance(j.get("validStart"), (int, float)) else "", str(j.get("remote")) == "1") for j in found)


def trakstar(board, extra=""):
    found = paged(lambda n: dicts(get_json(
        f"https://jsapi.recruiterbox.com/v1/openings?client_name={label(board)}&limit=50&offset={n * 50}").get("objects")), 50)
    return rows(row(j.get("title"), j.get("hosted_url"), place(*(sub(j.get("location")).get(k) for k in ("city", "state", "country"))), "",
                    j.get("allows_remote") is True) for j in found)


def polymer(board, extra=""):
    found = paged(lambda n: dicts(get_json(f"https://api.polymer.co/v1/hire/organizations/{label(board)}/jobs?page={n + 1}").get("items")), 50)
    return rows(row(j.get("title"), j.get("job_post_url") or f"https://jobs.polymer.co/{board}/{ids(j.get('id'))}",
                    j.get("display_location") or place(j.get("city"), j.get("country")), day(j.get("published_at")),
                    bool(re.match(r"(?!no\b).*\bremote\b", str(j.get("remoteness_pretty") or ""), re.I))) for j in found)


def careerpuck(board, extra=""):
    return rows(row(j.get("title"), j.get("publicUrl") or j.get("applyUrl"), j.get("location"), day(j.get("postedAt")), remote("", j.get("location")))
                for j in dicts(get_json(f"https://api.careerpuck.com/v1/public/job-boards/{label(board)}").get("jobs")))


def harri(board, extra=""):
    api = "https://gateway.harri.com/core/api/v1"
    brand = sub(get_json(f"{api}/profile/slug/{label(board)}").get("data")).get("id")
    if not isinstance(brand, int):
        raise BoardUnavailable("api_error")
    found = get_json(f"{api}/harri_search/search_jobs", method="POST", json_body={
        "start": 0, "size": 100, "source": "web", "brand_level_ids": [brand], "sort": ["publish_date"], "sort_type": "desc"})
    return rows(row(j.get("aliasPosition") or sub(j.get("position")).get("name"), f"https://harri.com/{board}/job/{ids(j.get('id'))}",
                    " | ".join(place(loc.get("city"), loc.get("state"), loc.get("country")) for loc in dicts(j.get("locations"))[:3]),
                    day(j.get("publishTime"))) for j in dicts(sub(found.get("data")).get("results")))


def eightfold(board, extra="", query=""):
    """Eightfold's own search, 10 a page. A site moved to its newer search answers 403 on the old one, so the newer one is asked."""
    host, _, domain = str(board).partition("/")
    host, domain = label(host), label(domain or f"{str(board).split('.')[0]}.com")
    params = f"domain={domain}" + (f"&query={quote(query, safe='')}" if query else "")

    def page(n, newer):
        if newer:
            return dicts(sub(get_json(f"https://{host}/api/pcsx/search?{params}&start={n * 10}").get("data")).get("positions"))
        return dicts(get_json(f"https://{host}/api/apply/v2/jobs?{params}&start={n * 10}&num=10").get("positions"))
    try:
        found = paged(lambda n: page(n, False), 10)
    except public_http.PublicHTTPError as exc:
        if exc.code != "authorization_failed":
            raise
        found = paged(lambda n: page(n, True), 10)
    out = []
    for j in found:
        made = j.get("postedTs") or j.get("t_create")
        out.append(row(j.get("name"), j.get("canonicalPositionUrl") or f"https://{host}/careers/job/{ids(j.get('id'))}",
                       "; ".join(text(x) for x in (j.get("locations") or [])[:3] if isinstance(x, str)) or j.get("location"),
                       day(made * 1000) if isinstance(made, (int, float)) else "", remote(j.get("work_location_option") or j.get("workLocationOption"))))
    return rows(out)


def ultipro(board, extra=""):
    host, _, path = str(board).partition("/")
    if not re.fullmatch(r"recruiting\d?\.ultipro\.(?:com|ca)", host) or not re.fullmatch(r"[A-Za-z0-9]{4,20}/JobBoard/[0-9a-fA-F-]{36}", path):
        raise BoardUnavailable("api_error")
    base = f"https://{host}/{path}"
    found = paged(lambda n: dicts(get_json(f"{base}/JobBoardView/LoadSearchResults", method="POST", json_body={
        "opportunitySearch": {"Top": 50, "Skip": n * 50, "QueryString": "", "OrderBy": [], "Filters": []}, "matchCriteria": {}}).get("opportunities")), 50)
    out = []
    for j in found:
        spots = [sub(loc.get("Address")) for loc in dicts(j.get("Locations"))]
        out.append(row(j.get("Title"), f"{base}/OpportunityDetail?opportunityId={ids(j.get('Id'))}",
                       "; ".join(place(a.get("City"), sub(a.get("State")).get("Name"), sub(a.get("Country")).get("Name")) for a in spots[:3]), day(j.get("PostedDate"))))
    return rows(out)


def ukg_ready(board, extra=""):
    host, _, company = str(board).partition("/")
    if not re.fullmatch(r"secure\d{0,2}\.saashr\.com", host):
        raise BoardUnavailable("api_error")
    found = get_json(f"https://{host}/ta/rest/ui/recruitment/companies/%7C{label(company)}/job-requisitions?offset=1&size=100")
    return rows(row(j.get("job_title"), f"https://{host}/ta/{company}.careers?ShowJob={ids(j.get('id'))}",
                    place(*(sub(j.get("location")).get(k) for k in ("city", "state", "country"))), "", j.get("is_remote_job") is True)
                for j in dicts(found.get("job_requisitions")))


# ---- more systems, read when their link is pasted (career-ops 3669d390) --------------------------------------------------

def _json_after(source, marker):
    """The JSON value a page's own script holds straight after `marker`."""
    at = source.find(marker)
    try:
        return json.JSONDecoder(strict=False).raw_decode(source[at + len(marker):].lstrip())[0] if at >= 0 else None
    except (ValueError, RecursionError):
        return None


def _flight(page_html, key):
    """One value from the data stream a Next.js page carries for its own scripts."""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', page_html)
    try:
        return _json_after("".join(json.loads(chunk, strict=False) for chunk in chunks), f'"{key}":')
    except ValueError:
        return None


def need(value) -> list:
    """A list the board must have; a page or reply without it is a failure, not an empty board."""
    if not isinstance(value, list):
        raise BoardUnavailable("api_error")
    return dicts(value)


def parts_of(board, count) -> list:
    parts = [label(part) for part in str(board).split("/")]
    if len(parts) != count:
        raise BoardUnavailable("api_error")
    return parts


# label -> (list page, what the path of one posting looks like, title, place, date); the last three are CSS inside the posting's row
PAGES = {
    "ApplicantStack": ("https://{0}.applicantstack.com/x/openings", r"^/x/detail/\w+/?$", "", "td:nth-of-type(2)", ""),
    "CareerPlug": ("https://{0}.careerplug.com/jobs", r"^/jobs/\d+$", ".name", ".job-location", ""),
    "Factorial": ("https://{0}.factorialhr.{1}/", r"/job_posting/[a-z0-9-]+", "", "", ""),
    "HiringThing": ("https://{0}.hiringthing.com/", r"^/job/\d+", "h2", ".job-location", ""),
    "HiringRoom": ("https://{0}.hiringroom.com/jobs", r"^/jobs/get_vacancy/[a-f0-9]+$", ".name__vacancy", ".font-weight-light", ""),
    "iCIMS": ("https://{0}.icims.com/jobs/search?ss=1&in_iframe=1", r"^/jobs/\d+/[^/]+/job$", "h3", ".header.left span:not(.field-label)", ""),
    "inRecruiting": ("https://{0}.intervieweb.it/it/career", r"^/jobs/[^/]+-\d+/[a-z]{2}/?$", "h3", "[title=Sede]", ""),
    "Jobvite": ("https://jobs.jobvite.com/{0}?fr=true&nl=1", r"^/(?:careers/)?[^/]+/job/\w+$", "", ".jv-job-list-location", ""),
    "Lucca": ("https://jobs.world.luccasoftware.com/{0}", r"^/[^/]+/[^/]+-[0-9a-f]{12}$", "", ".palette-glacier", ""),
    "Refline": ("https://apply.refline.ch/{0}/search.html?form.buttons.query=1&lang=en", r"^/\d+/\d+/pub/", "", ".workplace", ".published"),
    "Umantis": ("https://{0}.umantis.com/Jobs/All", r"^/Vacancies/\d+/Description/", "", "", ""),
    "Verismo": ("https://{0}.verismo.hr/jobs", r"^/jobs/ad/\w+$", "", "td:nth-of-type(3)", ""),
    "Workstream": ("https://www.workstream.us/j/{0}/{1}/positions", r"^/j/[0-9a-f]{8}/[^/]+/[^/]+/.+-[0-9a-f]{8}$", "", ".position-address", ""),
}


def _listed(name):
    def read(board, extra=""):
        link, pattern, title_css, *css = PAGES[name]
        base = link.format(*parts_of(board, 2 if "{1}" in link else 1))
        out = []
        for anchor, url in _anchors(get_page(base), base, pattern):
            found = ["", ""]
            for box in (anchor, *list(anchor.parents)[:8]):  # outwards, until the box also holds another posting
                if len({a["href"] for a in box.find_all("a", href=True) if re.search(pattern, urlparse(urljoin(base, a["href"])).path)}) > 1:
                    break
                for at, rule in enumerate(css):
                    part = box.select_one(rule) if rule and not found[at] else None
                    if part:
                        for hidden in part.select(".sr-only"):
                            hidden.decompose()
                        found[at] = part.get_text(" ", strip=True)
            title = anchor.select_one(title_css) if title_css else None
            out.append(row((title or anchor).get_text(" "), url, found[0], day(found[1]), remote("", found[0])))
        return rows(out)
    return read


def _rss(url, title=lambda item: child(item, "title"), where=lambda item: ""):
    return rows(row(title(item), child(item, "link"), where(item), day(child(item, "pubDate")), remote("", where(item)))
                for item in get_xml(url).iter() if local(item.tag) == "item")


def talentsoft(board, extra=""):
    return _rss(f"https://{label(board)}.talent-soft.com/handlers/offerRss.ashx",
                lambda item: re.sub(r"^\s*\d{2,4}-\w+\s*[-:–—]\s*", "", child(item, "title")))  # "2026-117 - Engineer"


def varbi(board, extra=""):
    return _rss(f"https://{label(board)}.varbi.com/what:rssfeed/")


def kula(board, extra=""):
    def where(item):
        return "; ".join(place(child(office, "city"), child(office, "state"), child(office, "country")) or child(office, "officeName")
                         for office in item if local(office.tag) == "location")
    return _rss(f"https://careers.kula.ai/{label(board)}/feed", where=where)


def easycruit(board, extra=""):
    out = []
    for vacancy in (node for node in get_xml(f"https://{label(board)}.easycruit.com/export/xml/vacancy/list.xml").iter() if local(node.tag) == "Vacancy"):
        named = {}
        for node in vacancy.iter():  # the first language version comes first
            named.setdefault(local(node.tag), node)
        words = {tag: (named[tag].text or "") if tag in named else "" for tag in ("Title", "VacancyURL", "Location")}
        out.append(row(words["Title"], words["VacancyURL"].strip(), place(words["Location"], named["Country"].get("name") if "Country" in named else ""),
                       day(vacancy.get("date_start"))))
    return rows(out)


def comeet(board, extra=""):
    slug, uid = parts_of(board, 2)
    found = need(_json_after(get_page(f"https://www.comeet.com/jobs/{slug}/{uid}"), "COMPANY_POSITIONS_DATA = "))
    return rows(row(j.get("name"), j.get("url_comeet_hosted_page") or j.get("url_active_page"),
                    sub(j.get("location")).get("name") or place(sub(j.get("location")).get("city"), sub(j.get("location")).get("country")),
                    day(j.get("time_updated")), remote(j.get("workplace_type")) or sub(j.get("location")).get("is_remote") is True) for j in found)


def dover(board, extra=""):
    slug, api = label(board), "https://app.dover.com/api/v1"
    company = str(sub(get_json(f"{api}/careers-page-slug/{slug}")).get("id") or "")
    found = need(sub(get_json(f"{api}/careers-page/{label(company)}/jobs?limit=300&offset=0")).get("results"))
    return rows(row(j.get("title"), f"https://app.dover.com/apply/{slug}/{ids(j.get('id'))}",
                    "; ".join(text(sub(loc.get("location_option")).get("display_name") or loc.get("name")) for loc in dicts(j.get("locations"))[:3]), "",
                    any(str(loc.get("location_type")).upper() == "REMOTE" for loc in dicts(j.get("locations"))))
                for j in found if j.get("is_published") is not False and j.get("is_sample") is not True)


def dvinci(board, extra=""):
    found = need(get_json(f"https://{label(board)}.dvinci-hr.com/jobPublication/list.json"))
    return rows(row(j.get("position"), j.get("jobPublicationURL") or re.sub(r"/apply$", "", str(j.get("applicationFormURL") or "")),
                    "; ".join(place(loc.get("name"), sub(loc.get("country")).get("name")) for loc in dicts(sub(j.get("jobOpening")).get("locations"))[:3])
                    or sub(j.get("jobOpening")).get("location"), day(j.get("startDate"))) for j in found)


def flatchr(board, extra=""):
    out = []
    for item in need(sub(get_json(f"https://careers.flatchr.io/company/{label(board)}.json")).get("items")):
        j = sub(item.get("vacancy")) or item
        spot = sub(j.get("address"))
        if item.get("published") is not False:
            out.append(row(j.get("title"), f"https://careers.flatchr.io/company/{board}/vacancy/{ids(j.get('slug') or j.get('id'))}/",
                           place(spot.get("locality") or spot.get("city"), spot.get("country")), day(j.get("created_at") or item.get("created_at"))))
    return rows(out)


def appone(board, extra=""):
    return rows(row(j.get("jobTitle"), f"https://apply.appone.com/job/{ids(j.get('jobPostId'))}", j.get("location"), day(j.get("datePosted")))
                for j in need(sub(get_json(f"https://jobs.appone.com/api/portal/v1/companyjobposts/{label(board)}")).get("jobPosts")))


def higherme(board, extra=""):
    found = paged(lambda n: need(sub(get_json(f"https://api.higherme.com/classic/jobs?page={n + 1}&limit=100&includes=location,location.brand"
                                              f"&filters%5Bbrand.id%5D={label(board)}")).get("data")), 100)
    out = []
    for j in found:
        about, spot = sub(j.get("attributes")), sub(sub(sub(j.get("relations")).get("location")).get("attributes"))
        if about.get("status") == "published":
            out.append(row(about.get("title"), f"https://app.higherme.com/jobs/{ids(j.get('id'))}",
                           place(spot.get("city"), sub(spot.get("state")).get("name"), sub(spot.get("country")).get("name"))))
    return rows(out)


def inhire(board, extra=""):
    found = need(sub(get_json("https://api.inhire.app/job-posts/public/pages", headers={"X-Tenant": label(board)})).get("jobsPage"))
    return rows(row(j.get("displayName"), f"https://{board}.inhire.app/vagas/{ids(j.get('jobId'))}/vaga", j.get("location"), "", remote(j.get("workplaceType")))
                for j in found if j.get("status") == "published")


def hrmanager(board, extra=""):
    out = []
    for j in need(sub(get_json(f"https://api.hr-manager.net/JobPortal.svc/{label(board)}/PositionList/json/")).get("Items")):
        made = re.match(r"/Date\((\d{1,16})", str(j.get("Published") or j.get("Created") or ""))
        out.append(row(j.get("Name"), j.get("AdvertisementUrlSecure") or j.get("AdvertisementUrl"),
                       j.get("WorkPlace") or sub(j.get("Department")).get("City"), day(int(made[1])) if made else ""))
    return rows(out)


def talentech(board, extra=""):
    feed = re.search(r"careersites-api\.talentech\.io/feed/([0-9a-f-]{36})(?:\?(?:[^\"'<>\s#]*&(?:amp;)?)?domain_id=([0-9a-f-]{36}))?",
                     get_page(f"https://jobs.talentech.com/{label(board)}"), re.I)
    if not feed:
        raise BoardUnavailable("api_error")
    found = need(get_json(f"https://careersites-api.talentech.io/feed/{feed[1]}" + (f"?domain_id={feed[2]}" if feed[2] else "")))
    return rows(row(j.get("title"), j.get("job_ad"), j.get("location")) for j in found)


def jibeapply(board, extra=""):
    origin = f"https://{label(board)}.jibeapply.com"
    found = paged(lambda n: need(sub(get_json(f"{origin}/api/jobs?page={n + 1}&limit=100")).get("jobs")), 100)
    jobs = [sub(j.get("data")) or j for j in found]
    return rows(row(j.get("title"), f"{origin}/jobs/{ids(j.get('slug') or j.get('req_id'))}", j.get("full_location") or place(j.get("city"), j.get("country")),
                    day(j.get("posted_date"))) for j in jobs)


def prevueaps(board, extra=""):
    origin = f"https://{label(board)}.prevueaps.ca"
    site = re.search(r"/core/jobs/(\d+)|data-domain-id\s*=\s*[\"'](\d+)|[\"']?(?:domainId|siteId)[\"']?\s*[:=]\s*[\"']?(\d+)", get_page(f"{origin}/jobs/"), re.I)
    if not site:
        raise BoardUnavailable("api_error")
    shown = quote(json.dumps({"showDate": True, "showLocation": True, "showWorkplaceType": True}), safe="")
    found = need(sub(sub(get_json(f"{origin}/core/jobs/{site[1] or site[2] or site[3]}?getParams={shown}")).get("data")).get("jobs"))
    return rows(row(j.get("title"), j.get("jobUrl"), j.get("jobLocation") or place(j.get("city"), j.get("stateName"))) for j in found)


def collage(board, extra=""):
    found = get_json(f"https://api.collage.co/v1/positions/{label(board)}")
    return rows(row(j.get("title"), j.get("hostedUrl") or j.get("url"), "; ".join(map(str, j["location"][:3])) if isinstance(j.get("location"), list) else j.get("location"),
                    day(j.get("createdDate") or j.get("createdAt"))) for j in need(found.get("positions") if isinstance(found, dict) else found))


def redrover(board, extra=""):
    found = sub(get_json("https://api.redroverk12.com/graphql", method="POST", json_body={
        "operationName": "GetJobPostings", "variables": {"search": {"orgId": label(board), "searchTerm": "", "locationIds": [], "jobPostingCategoryIds": []}},
        "query": "query GetJobPostings($search: JobPostingSearchInput!) { jobSeekerSiteUnauthenticated { jobPostingSearch(search: $search) { "
                 "results { id name organizationName location { name } activePublicOnDateUtc closedOnDateUtc allowsRemote } } } }"}))
    listed = sub(sub(sub(found.get("data")).get("jobSeekerSiteUnauthenticated")).get("jobPostingSearch")).get("results")
    return rows(row(j.get("name"), f"https://jobs.redroverk12.com/org/{board}/opening/{ids(j.get('id'))}",
                    place(sub(j.get("location")).get("name"), j.get("organizationName")), day(j.get("activePublicOnDateUtc")), j.get("allowsRemote") is True)
                for j in need(listed) if j.get("activePublicOnDateUtc") and not j.get("closedOnDateUtc"))


def adp_workforce(board, extra=""):
    company, center = parts_of(board, 2)
    where = f"cid={company}&ccId={center}"
    found = paged(lambda n: need(sub(get_json("https://workforcenow.adp.com/mascsr/default/careercenter/public/events/staffing/v1/job-requisitions"
                                              f"?{where}&$skip={n * 20}&$top=20&lang=en_US&locale=en_US")).get("jobRequisitions")), 20)
    out = []
    for j in found:
        own = next((f.get("stringValue") for f in dicts(sub(j.get("customFieldGroup")).get("stringFields"))
                    if sub(f.get("nameCode")).get("codeValue") == "ExternalJobID"), None)
        out.append(row(j.get("requisitionTitle"), f"https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html?{where}&lang=en_US&type=JS"
                       f"&jobId={ids(own or j.get('itemID'))}&jwId={ids(j.get('itemID'))}",
                       "; ".join(text(sub(loc.get("nameCode")).get("shortName") or sub(loc.get("nameCode")).get("longName")) for loc in dicts(j.get("requisitionLocations"))[:3]),
                       day(j.get("postDate"))))
    return rows(out)


def werecruit(board, extra=""):
    out = []
    for j in need(_json_after(get_page(f"https://careers.werecruit.io/en/{label(board)}"), "window.allOffers = ")):
        titles = sub(j.get("Title"))
        out.append(row(titles.get("en-gb") or next(iter(titles.values()), ""), j.get("Url"),
                       place(j.get("Address_City"), j.get("Address_Region")) or j.get("Subsidiary_Name"), day(j.get("PublicationStartDate"))))
    return rows(out)


def deel(board, extra=""):
    out = []
    for j in need(_flight(get_page(f"https://jobs.deel.com/{label(board)}"), "jobPostings")):
        job = sub(j.get("job"))
        spots = [sub(loc.get("location")) for loc in dicts(job.get("jobLocations"))]
        out.append(row(j.get("title"), f"https://jobs.deel.com/{board}/job-details/{ids(j.get('id'))}/overview",
                       "; ".join(place(spot.get("name"), sub(spot.get("country")).get("name")) for spot in spots[:3]), day(j.get("createdAt")), remote(job.get("workArrangementEnum"))))
    return rows(out)


def onlyfy(board, extra=""):
    def page(n):
        found = sub(_flight(get_page(f"https://{label(board)}.onlyfy.jobs/en" + (f"?page={n + 1}" if n else "")), "jobsData"))
        return need(found.get("data")), sub(found.get("meta")).get("totalPages")
    jobs, total = page(0)
    for n in range(1, min(total if isinstance(total, int) else 1, MAX_PAGES)):
        jobs += page(n)[0]
    return rows(row(j.get("title"), j.get("jobAdUrl"), j.get("cityName"), day(j.get("publishedAt"))) for j in jobs)


def velorahr(board, extra=""):
    tenant, site = parts_of(board, 2)
    origin = f"https://{tenant}.career.velorahr.com/{site}"
    return rows(row(j.get("clean_title") or j.get("title"), j.get("offer_url"), place(j.get("city"), j.get("province"), j.get("country")),
                    day(j.get("created_at")), remote(j.get("work_mode"))) for j in need(_flight(get_page(origin), "jobOffers")))


def cvwarehouse(board, extra=""):
    base = f"https://jobpage.cvwarehouse.com/?companyGuid={label(board)}&lang=en-US"
    out = []
    for card in BeautifulSoup(get_page(base), "html.parser").select("[data-item-collection]"):
        link = card.select_one("a.jobLink[data-jobid]")
        out.append(row(card.get("data-filter-keywordsearchtitle"), f"{base}&job={ids(link['data-jobid'])}" if link else "", card.get("data-filter-city")))
    return rows(out)


def prospective(board, extra=""):
    base = f"https://{label(board)}.prospective.ch/"
    out = []
    for n in range(1, MAX_PAGES + 1):
        soup = BeautifulSoup(get_page(f"{base}index.cfm?sprCd=en&wlgo=1&seq={n}"), "html.parser")
        for card in soup.select(".platform-item"):
            anchor, where = card.select_one(".itemlist_title a, .itemlist_jobtitle a"), card.select_one(".itemlist_niederlassung, #workplace")
            opened = re.search(r"window\.open\('([^']+)'", anchor.get("onclick", "")) if anchor else None
            if anchor:
                out.append(row(anchor.get_text(" "), urljoin(base, opened[1] if opened else anchor.get("href", "")), where.get_text(" ") if where else ""))
        if not soup.find("a", href=re.compile(rf"\bseq={n + 1}\b")):
            break
    return rows(out)


def reachmee(board, extra=""):
    host, installation, customer, site, validator = parts_of(board, 5)
    base = f"https://{host}.reachmee.com/ext/{installation}/{customer}/main?site={site}&validator={validator}&lang=UK"
    return rows(row(anchor.get_text(" "), url) for anchor, url in _anchors(get_page(base), base, r"^/ext/I\d+/\d+/job$"))


def emply(board, extra=""):
    base = f"https://{label(board)}.career.emply.com/"
    listed = re.search(r"vacancies\s*:\s*JSON\.parse\(\s*'((?:[^'\\]|\\.)*)'", get_page(base), re.S)
    try:  # a JSON list inside a JavaScript string
        found = json.loads(re.sub(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)",
                                  lambda m: chr(int(m[1][1:], 16)) if len(m[1]) > 1 else {"n": "\n", "r": "\r", "t": "\t"}.get(m[1], m[1]), listed[1])) if listed else None
    except ValueError:
        found = None
    return rows(row(j.get("title"), j.get("externalCseAdLink") or f"{base}ad/{ids(j.get('titleAsUrl'))}/{ids(j.get('shortId'))}", j.get("location"),
                    day(j.get("published") or j.get("created"))) for j in need(found))


def radancy(board, extra=""):
    host, _, language = str(board).partition("/")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host) or not re.fullmatch(r"(?:[a-z]{2}(?:-[a-z]{2})?)?", language):
        raise BoardUnavailable("api_error")
    base = f"https://{host}/{language + '/' if language else ''}search-jobs"
    out = []
    for anchor in BeautifulSoup(get_page(base), "html.parser").select("a[data-job-id][href*='/job/']"):
        title, where = anchor.find(re.compile(r"^h[1-6]$")), anchor.select_one("[class*=location]")
        out.append(row((title or anchor).get_text(" "), urljoin(base, anchor["href"]), where.get_text(" ") if where else "", "",
                       remote("", where.get_text(" ") if where else "")))
    return rows(out)


def jobylon(board, extra=""):
    kind, number = parts_of(board, 2)
    source, out = get_page(f"https://cdn.jobylon.com/jobs/{kind}/{number}/embed/v2/"), []
    if "embed_v2" not in source:
        raise BoardUnavailable("api_error")
    for block in re.split(r"\bid:\s*'\d+',", source)[1:]:
        words = {key: re.sub(r"\\(.)", r"\1", value) for key, value in re.findall(r"^\s*(url|title|locations_text):\s*'((?:[^'\\\n]|\\.)*)'", block, re.M)}
        out.append(row(words.get("title"), words.get("url"), words.get("locations_text")))
    return rows(out)


def taleo(board, extra=""):
    tenant, section = parts_of(board, 2)
    base = f"https://{tenant}.taleo.net/careersection"
    portal = re.search(r"[?&]portal=(\d+)|[\"']portal(?:Id)?[\"']?\s*[:=]\s*[\"']?(\d+)", get_page(f"{base}/{section}/jobsearch.ftl?lang=en"), re.I)
    if not portal:
        raise BoardUnavailable("api_error")

    def page(n):
        return need(sub(get_json(f"{base}/rest/jobboard/searchjobs?lang=en&portal={portal[1] or portal[2]}", method="POST", json_body={
            "multilineEnabled": False, "sortingSelection": {"sortBySelectionParam": "5", "ascendingSortingOrder": "true"},
            "fieldData": {"fields": {"KEYWORD": "", "LOCATION": ""}, "valid": True}, "filterSelectionParam": {"searchFilterSelections": []},
            "advancedSearchFiltersSelectionParam": {"searchFilterSelections": []}, "pageNo": n + 1})).get("requisitionList"))
    out = []
    for j in paged(page, 25):
        title, where, *_ = [*(j.get("column") or []), "", ""]
        try:  # places come as a JSON list in a string
            where = "; ".join(map(str, json.loads(where)[:3])) if str(where).startswith("[") else where
        except ValueError:
            pass
        out.append(row(title, f"{base}/{section}/jobdetail.ftl?job={ids(j.get('contestNo') or j.get('jobId'))}&lang=en", where))
    return rows(out)


# A link that looks like one posting: a jobs-like folder, then a name or number of its own.
POSTING_PATH = re.compile(r"/(?:jobs?|job-?details?|careers?|vacanc(?:y|ies)|vacatures?|positions?|openings?|opportunit(?:y|ies)|offers?|offres?|"
                          r"postings?|roles?|stellen\w*|empleos?|vagas?|details|o|p)/(?:[^?#]*/)?(?=[^/?#]*(?:\d|-))(?![^/?#]*\.(?:xml|pdf|json|jpe?g|png)$)[^/?#]{4,}/?$", re.I)
NOT_A_TITLE = re.compile(r"^(?:apply|view|see|read|learn|more|all|search|browse|back|home|login|sign|share|save|skip|to the|faq|how|why|our|meet|about|life at|job alerts?|privacy|cookies?|terms|"
                         r"spontaneous|en|de|fr|es)\b(?!.*\b(?:engineer|manager|analyst|developer|designer|specialist|lead)\b)", re.I)


def _postings(node) -> list:
    """Every schema.org JobPosting inside one JSON-LD block."""
    if isinstance(node, list):
        return [found for item in node for found in _postings(item)]
    if not isinstance(node, dict):
        return []
    kind = node.get("@type")
    if kind == "JobPosting" or isinstance(kind, list) and "JobPosting" in kind:
        return [node]
    return [found for key in ("@graph", "itemListElement", "item", "mainEntity") for found in _postings(node.get(key))]


def careers_page(board, extra=""):
    """Any other company's careers page: the job data it publishes for search engines, else its links to single postings."""
    host, _, path = str(board).partition("/")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host) or not re.fullmatch(r"[\w.~%/@+-]{0,200}", path):
        raise BoardUnavailable("api_error")
    base = f"https://{host}/{path}"
    page_html, out = get_page(base), []
    soup = BeautifulSoup(page_html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            found = _postings(json.loads(script.string or ""))
        except (ValueError, RecursionError):
            continue
        for j in found:
            where = j.get("jobLocation")
            address = sub(sub(where[0] if isinstance(where, list) and where else where).get("address"))
            country = address.get("addressCountry")
            out.append(row(j.get("title"), urljoin(base, str(j.get("url") or "")), place(address.get("addressLocality"), address.get("addressRegion"),
                           country.get("name") if isinstance(country, dict) else country), day(j.get("datePosted")), j.get("jobLocationType") == "TELECOMMUTE"))
    if not rows(out):
        for anchor, url in _anchors(page_html, base, POSTING_PATH):
            title = text((anchor.find(re.compile(r"^h[1-6]$")) or anchor).get_text(" "))
            if 4 <= len(title) <= 160 and not NOT_A_TITLE.match(title) and url.rstrip("/") != base.rstrip("/"):
                out.append(row(title, url, "", "", remote("", title)))
    return rows(out)[:300]


# label -> the careers page a person opens; {0}, {1}... are the parts of the board id
MORE_LINKS = {
    "ADP Workforce Now": "https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html?cid={0}&ccId={1}",
    "ApplicantStack": "https://{0}.applicantstack.com/x/openings",
    "AppOne": "https://jobs.appone.com/{0}",
    "CareerPlug": "https://{0}.careerplug.com/jobs",
    "Collage": "https://secure.collage.co/jobs/{0}",
    "Comeet": "https://www.comeet.com/jobs/{0}/{1}",
    "CVWarehouse": "https://jobpage.cvwarehouse.com/?companyGuid={0}",
    "Deel": "https://jobs.deel.com/{0}",
    "Dover": "https://app.dover.com/jobs/{0}",
    "d.vinci": "https://{0}.dvinci-hr.com/",
    "EasyCruit": "https://{0}.easycruit.com/",
    "Emply": "https://{0}.career.emply.com/",
    "Factorial": "https://{0}.factorialhr.{1}/",
    "Flatchr": "https://careers.flatchr.io/company/{0}",
    "HigherMe": "https://app.higherme.com/careers/{0}",
    "HiringRoom": "https://{0}.hiringroom.com/jobs",
    "HiringThing": "https://{0}.hiringthing.com/",
    "HR Manager": "https://candidate.hr-manager.net/vacancies/list.aspx?customer={0}",
    "iCIMS": "https://{0}.icims.com/jobs/search?ss=1",
    "InHire": "https://{0}.inhire.app/vagas",
    "inRecruiting": "https://{0}.intervieweb.it/it/career",
    "Jibe": "https://{0}.jibeapply.com/jobs",
    "Jobvite": "https://jobs.jobvite.com/{0}",
    "Jobylon": "https://emp.jobylon.com/{0}/{1}/",
    "Kula": "https://careers.kula.ai/{0}",
    "Lucca": "https://jobs.world.luccasoftware.com/{0}",
    "onlyfy": "https://{0}.onlyfy.jobs/en",
    "PrevueAPS": "https://{0}.prevueaps.ca/jobs/",
    "Prospective": "https://{0}.prospective.ch/",
    "Radancy": "https://{0}/{1}/search-jobs",
    "ReachMee": "https://{0}.reachmee.com/ext/{1}/{2}/main?site={3}&validator={4}&lang=UK",
    "Red Rover": "https://jobs.redroverk12.com/org/{0}",
    "Refline": "https://apply.refline.ch/{0}/search.html",
    "Talentech": "https://jobs.talentech.com/{0}",
    "Talentsoft": "https://{0}.talent-soft.com/",
    "Taleo": "https://{0}.taleo.net/careersection/{1}/jobsearch.ftl",
    "Umantis": "https://{0}.umantis.com/Jobs/All",
    "Varbi": "https://{0}.varbi.com/",
    "VeloraHR": "https://{0}.career.velorahr.com/{1}",
    "Verismo": "https://{0}.verismo.hr/jobs",
    "WeRecruit": "https://careers.werecruit.io/en/{0}",
    "Workstream": "https://www.workstream.us/j/{0}/{1}",
}


def careers_url(board_label: str, slug: str, extra: str = "") -> str:
    """The company's careers page on its job system, for a person to open themselves."""
    slug, parts = str(slug or ""), str(slug or "").split("/")
    if board_label in MORE_LINKS:
        link = MORE_LINKS[board_label]
        return public_http.normalized_link(link.format(*parts).replace("//search-jobs", "/search-jobs")) if len(parts) == link.count("{") else ""
    pages = {
        "Greenhouse": lambda: f"https://job-boards.{'eu.' if extra == 'eu' else ''}greenhouse.io/{slug}",
        "Lever": lambda: f"https://jobs.{'eu.' if extra == 'eu' else ''}lever.co/{slug}",
        "Ashby": lambda: f"https://jobs.ashbyhq.com/{slug}",
        "SmartRecruiters": lambda: f"https://careers.smartrecruiters.com/{slug}",
        "Workable": lambda: f"https://apply.workable.com/{slug}/",
        "Recruitee": lambda: f"https://{slug}.recruitee.com/",
        "Breezy HR": lambda: f"https://{slug}.breezy.hr/",
        "Pinpoint": lambda: f"https://{slug}.pinpointhq.com/",
        "Rippling": lambda: f"https://ats.rippling.com/{slug}/jobs",
        "Taleez": lambda: f"https://{slug}.taleez.com/",
        "ClearCompany": lambda: "",
        "Oracle Recruiting": lambda: f"https://{parts[0]}/hcmUI/CandidateExperience/en/sites/{parts[1]}/jobs" if len(parts) == 2 else "",
        "ADP": lambda: f"https://myjobs.adp.com/{slug}/cx/job-listing",
        "Teamtailor": lambda: f"https://{slug}.teamtailor.com/jobs",
        "Homerun": lambda: f"https://{slug}.homerun.co/",
        "Personio": lambda: f"https://{slug}.jobs.personio.{'com' if extra == 'com' else 'de'}/",
        "Workday": lambda: (f"https://{parts[1]}.myworkdaysite.com/recruiting/{parts[0]}/{parts[2]}" if extra == "site"
                            else f"https://{parts[0]}.{parts[1]}.myworkdayjobs.com/{parts[2]}") if len(parts) == 3 else "",
        "Phenom": lambda: f"https://{slug}/",
        "JOIN": lambda: f"https://join.com/companies/{slug}",
        "ApplicantPro": lambda: f"https://{slug}.applicantpro.com/jobs/",
        "Cornerstone": lambda: f"https://{parts[0]}.csod.com/ux/ats/careersite/{parts[1]}/home?c={parts[2]}" if len(parts) == 3 else "",
        "Paylocity": lambda: f"https://recruiting.paylocity.com/Recruiting/Jobs/All/{slug}",
        "JazzHR": lambda: f"https://{slug}.applytojob.com/apply",
        "SAP SuccessFactors": lambda: f"https://{slug}/",
        "Avature": lambda: f"https://{slug}.avature.net/careers",
        "PageUp": lambda: f"https://careers.pageuppeople.com/{slug}/listing/",
        "BambooHR": lambda: f"https://{slug}.bamboohr.com/careers",
        "HiBob": lambda: f"https://{slug}.careers.hibob.com/jobs",
        "Zoho Recruit": lambda: f"https://{slug}.zohorecruit.{ZOHO_DOMAINS.get(extra, 'com')}/jobs/Careers",
        "Dayforce": lambda: f"https://jobs.dayforcehcm.com/{extra or 'en-US'}/{slug}" if len(parts) == 2 else "",
        "Keka": lambda: f"https://{slug}.keka.com/careers",
        "Darwinbox": lambda: f"https://{parts[0]}.darwinbox.{'com' if extra == 'com' else 'in'}/ms/candidatev2/{parts[1]}/careers/allJobs" if len(parts) == 2 else "",
        "RippleHire": lambda: f"https://{parts[0]}.ripplehire.com/candidate/?token={parts[1]}&source=CAREERSITE" if len(parts) == 2 else "",
        "TurboHire": lambda: f"https://{slug}.turbohire.co/",
        "Gem": lambda: f"https://jobs.gem.com/{slug}",
        "HireHive": lambda: f"https://{slug}.hirehive.com/",
        "Manatal": lambda: f"https://www.careers-page.com/{slug}",
        "Traffit": lambda: f"https://{slug}.traffit.com/career/",
        "Trakstar Hire": lambda: f"https://{slug}.hire.trakstar.com/",
        "Polymer": lambda: f"https://jobs.polymer.co/{slug}",
        "CareerPuck": lambda: f"https://app.careerpuck.com/job-board/{slug}",
        "Harri": lambda: f"https://harri.com/{slug}",
        "Eightfold": lambda: f"https://{parts[0]}/careers",
        "UKG Pro": lambda: f"https://{slug}/",
        "UKG Ready": lambda: f"https://{parts[0]}/ta/{parts[1]}.careers?CareersSearch" if len(parts) == 2 else "",
        "Careers page": lambda: f"https://{slug}",
    }
    return public_http.normalized_link(pages.get(board_label, lambda: "")()) if board_label in pages else ""


LINK_ONLY = {"Workday", "Dayforce", "Darwinbox"}

# key in the registry -> (label shown, reader)
READERS = {
    "greenhouse": ("Greenhouse", greenhouse), "lever": ("Lever", lever), "ashby": ("Ashby", ashby),
    "smartrecruiters": ("SmartRecruiters", smartrecruiters), "workable": ("Workable", workable), "recruitee": ("Recruitee", recruitee),
    "breezy": ("Breezy HR", breezy), "pinpoint": ("Pinpoint", pinpoint), "rippling": ("Rippling", rippling), "taleez": ("Taleez", taleez),
    "clearcompany": ("ClearCompany", clearcompany), "oraclecloud": ("Oracle Recruiting", oraclecloud), "adp-myjobs": ("ADP", adp_myjobs),
    "teamtailor": ("Teamtailor", teamtailor), "homerun": ("Homerun", homerun), "personio": ("Personio", personio),
    "workday": ("Workday", workday), "phenom": ("Phenom", phenom), "join": ("JOIN", join), "applicantpro": ("ApplicantPro", applicantpro),
    "csod": ("Cornerstone", csod), "paylocity": ("Paylocity", paylocity), "jazzhr": ("JazzHR", jazzhr),
    "successfactors": ("SAP SuccessFactors", successfactors), "avature": ("Avature", avature), "pageup": ("PageUp", pageup),
    "bamboohr": ("BambooHR", bamboohr), "hibob": ("HiBob", hibob), "zoho-recruit": ("Zoho Recruit", zoho_recruit),
    "dayforce": ("Dayforce", dayforce),
    # not in the registry: found by pasting the careers-page link
    "keka": ("Keka", keka), "darwinbox": ("Darwinbox", darwinbox), "ripplehire": ("RippleHire", ripplehire), "turbohire": ("TurboHire", turbohire),
    "gem": ("Gem", gem), "hirehive": ("HireHive", hirehive), "manatal": ("Manatal", manatal), "traffit": ("Traffit", traffit),
    "trakstar": ("Trakstar Hire", trakstar), "polymer": ("Polymer", polymer), "careerpuck": ("CareerPuck", careerpuck), "harri": ("Harri", harri),
    "eightfold": ("Eightfold", eightfold), "ultipro": ("UKG Pro", ultipro), "ukg-ready": ("UKG Ready", ukg_ready),
    "adp-workforcenow": ("ADP Workforce Now", adp_workforce),
    "applicantstack": ("ApplicantStack", _listed("ApplicantStack")),
    "appone": ("AppOne", appone),
    "careerplug": ("CareerPlug", _listed("CareerPlug")),
    "collage": ("Collage", collage),
    "comeet": ("Comeet", comeet),
    "cvwarehouse": ("CVWarehouse", cvwarehouse),
    "deel": ("Deel", deel),
    "dover": ("Dover", dover),
    "dvinci": ("d.vinci", dvinci),
    "easycruit": ("EasyCruit", easycruit),
    "emply": ("Emply", emply),
    "factorial": ("Factorial", _listed("Factorial")),
    "flatchr": ("Flatchr", flatchr),
    "higherme": ("HigherMe", higherme),
    "hiringroom": ("HiringRoom", _listed("HiringRoom")),
    "hiringthing": ("HiringThing", _listed("HiringThing")),
    "hrmanager": ("HR Manager", hrmanager),
    "icims": ("iCIMS", _listed("iCIMS")),
    "inhire": ("InHire", inhire),
    "inrecruiting": ("inRecruiting", _listed("inRecruiting")),
    "jibeapply": ("Jibe", jibeapply),
    "jobvite": ("Jobvite", _listed("Jobvite")),
    "jobylon": ("Jobylon", jobylon),
    "kula": ("Kula", kula),
    "lucca": ("Lucca", _listed("Lucca")),
    "onlyfy": ("onlyfy", onlyfy),
    "prevueaps": ("PrevueAPS", prevueaps),
    "prospective": ("Prospective", prospective),
    "radancy": ("Radancy", radancy),
    "reachmee": ("ReachMee", reachmee),
    "redrover": ("Red Rover", redrover),
    "refline": ("Refline", _listed("Refline")),
    "talentech": ("Talentech", talentech),
    "talentsoft": ("Talentsoft", talentsoft),
    "taleo": ("Taleo", taleo),
    "umantis": ("Umantis", _listed("Umantis")),
    "varbi": ("Varbi", varbi),
    "velorahr": ("VeloraHR", velorahr),
    "verismo": ("Verismo", _listed("Verismo")),
    "werecruit": ("WeRecruit", werecruit),
    "workstream": ("Workstream", _listed("Workstream")),
    "careers-page": ("Careers page", careers_page),
}
BY_LABEL = {name: reader for name, reader in READERS.values()}


# Careers-page links a person can paste, to the (label, board id, region) a reader takes (career-ops providers' detect()).
SUB = r"([a-z0-9][a-z0-9-]{0,62})"
LINKS = (
    (rf"(?:boards|job-boards)\.greenhouse\.io/{SUB}", "Greenhouse", ""), (rf"job-boards\.eu\.greenhouse\.io/{SUB}", "Greenhouse", "eu"),
    (rf"jobs\.lever\.co/{SUB}", "Lever", ""), (rf"jobs\.eu\.lever\.co/{SUB}", "Lever", "eu"),
    (rf"jobs\.ashbyhq\.com/([A-Za-z0-9._-]{{1,80}})", "Ashby", ""),
    (rf"(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9-]{{1,80}})", "SmartRecruiters", ""),
    (rf"apply\.workable\.com/{SUB}", "Workable", ""), (rf"{SUB}\.recruitee\.com", "Recruitee", ""),
    (rf"{SUB}\.breezy\.hr", "Breezy HR", ""), (rf"{SUB}\.pinpointhq\.com", "Pinpoint", ""),
    (rf"ats\.rippling\.com/{SUB}", "Rippling", ""), (rf"{SUB}\.taleez\.com", "Taleez", ""),
    (rf"{SUB}\.teamtailor\.com", "Teamtailor", ""), (rf"{SUB}\.homerun\.co", "Homerun", ""),
    (rf"{SUB}\.jobs\.personio\.de", "Personio", ""), (rf"{SUB}\.jobs\.personio\.com", "Personio", "com"),
    (rf"join\.com/companies/{SUB}", "JOIN", ""), (rf"{SUB}\.applicantpro\.com", "ApplicantPro", ""),
    (rf"{SUB}\.applytojob\.com", "JazzHR", ""), (rf"{SUB}\.avature\.net", "Avature", ""),
    (rf"{SUB}\.bamboohr\.com", "BambooHR", ""), (rf"{SUB}\.careers\.hibob\.com", "HiBob", ""),
    (rf"{SUB}\.zohorecruit\.com", "Zoho Recruit", ""), (rf"{SUB}\.zohorecruit\.eu", "Zoho Recruit", "eu"),
    (rf"{SUB}\.zohorecruit\.in", "Zoho Recruit", "in"),
    (r"jobs\.dayforcehcm\.com/([a-z]{2}-[A-Z]{2})/([A-Za-z0-9_-]{1,60})/([A-Za-z0-9_-]{1,60})", "Dayforce",
     lambda f: (f"{f[2]}/{f[3]}", f[1])),
    (rf"{SUB}\.keka\.com", "Keka", ""), (rf"{SUB}\.turbohire\.co", "TurboHire", ""), (rf"{SUB}\.hirehive\.com", "HireHive", ""),
    (rf"{SUB}\.darwinbox\.(in|com)(?:/ms/candidatev2/([a-z0-9_-]{{1,60}})/careers)?", "Darwinbox", lambda f: (f"{f[1]}/{f[3] or 'main'}", f[2])),
    (rf"{SUB}\.ripplehire\.com/candidate/?\?(?:[^#]*&)?token=([A-Za-z0-9]{{8,64}})", "RippleHire", lambda f: (f"{f[1]}/{f[2]}", "")),
    (r"jobs\.gem\.com/([A-Za-z0-9_-]{1,80})", "Gem", ""), (rf"www\.careers-page\.com/{SUB}", "Manatal", ""),
    (rf"{SUB}\.traffit\.com", "Traffit", ""), (rf"{SUB}\.hire\.trakstar\.com", "Trakstar Hire", ""),
    (rf"jobs\.polymer\.co/{SUB}", "Polymer", ""), (rf"app\.careerpuck\.com/job-board/{SUB}", "CareerPuck", ""),
    (r"harri\.com/([A-Za-z0-9_-]{1,80})", "Harri", ""),
    (r"([a-z0-9.-]+)/careers/?\?(?:[^#]*&)?domain=([a-z0-9.-]{3,80})", "Eightfold", lambda f: (f"{f[1]}/{f[2]}", "")),
    (rf"{SUB}\.eightfold\.ai", "Eightfold", lambda f: (f"{f[1]}.eightfold.ai/{f[1]}.com", "")),
    (r"(recruiting\d?\.ultipro\.(?:com|ca)/[A-Za-z0-9]{4,20}/JobBoard/[0-9a-fA-F-]{36})", "UKG Pro", ""),
    (r"(secure\d{0,2}\.saashr\.com)/ta/([A-Za-z0-9_-]{1,40})\.careers", "UKG Ready", lambda f: (f"{f[1]}/{f[2]}", "")),
    (r"workforcenow\.adp\.com/mascsr/default/mdf/recruitment/recruitment\.html\?(?=(?:[^#]*&)?cid=([\w-]{8,64}))(?=(?:[^#]*&)?ccId=(\w{3,40}))[^#]*", "ADP Workforce Now", lambda f: ("/".join(f.groups()), "")),
    (rf"{SUB}\.applicantstack\.com", "ApplicantStack", ""),
    (r"jobs\.appone\.com/([A-Za-z0-9_-]{1,80})", "AppOne", ""),
    (rf"{SUB}\.careerplug\.com", "CareerPlug", ""),
    (r"secure\.collage\.co/jobs/([A-Za-z0-9_-]{1,80})", "Collage", ""),
    (r"(?:www\.)?comeet\.com?/jobs/([A-Za-z0-9._-]{1,80})/([0-9A-Fa-f]{1,8}\.[0-9A-Fa-f]{1,8})", "Comeet", lambda f: ("/".join(f.groups()), "")),
    (r"jobpage\.cvwarehouse\.com/?\?(?:[^#]*&)?companyGuid=([0-9a-fA-F-]{36})", "CVWarehouse", ""),
    (r"jobs\.deel\.com/([A-Za-z0-9_-]{1,80})", "Deel", ""),
    (r"(?:jobs\.dover\.com|app\.dover\.com/jobs)/([A-Za-z0-9_-]{1,80})", "Dover", ""),
    (rf"{SUB}\.dvinci-hr\.com", "d.vinci", ""),
    (rf"{SUB}\.easycruit\.com", "EasyCruit", ""),
    (rf"{SUB}\.career\.emply\.com", "Emply", ""),
    (rf"{SUB}\.factorialhr\.([a-z.]{{2,6}})", "Factorial", lambda f: ("/".join(f.groups()), "")),
    (r"careers\.flatchr\.io/(?:[a-z]{2}/)?company/([A-Za-z0-9_-]{1,80})", "Flatchr", ""),
    (r"app\.higherme\.com/careers/([A-Za-z0-9_-]{1,80})", "HigherMe", ""),
    (rf"{SUB}\.hiringroom\.com", "HiringRoom", ""),
    (rf"{SUB}\.hiringthing\.com", "HiringThing", ""),
    (r"candidate\.hr-manager\.net/vacancies/list\.aspx\?(?:[^#]*&)?customer=([\w.-]{2,60})", "HR Manager", ""),
    (rf"{SUB}\.icims\.com", "iCIMS", ""),
    (rf"{SUB}\.inhire\.app", "InHire", ""),
    (rf"{SUB}\.intervieweb\.it", "inRecruiting", ""),
    (rf"{SUB}\.jibeapply\.com", "Jibe", ""),
    (r"jobs\.jobvite\.com/(?:careers/)?([A-Za-z0-9_-]{1,80})", "Jobvite", ""),
    (r"(?:emp|cdn)\.jobylon\.com/(?:jobs/)?(companies|company-groups)/(\d{1,12})(?:-[^/?#]*)?", "Jobylon", lambda f: ("/".join(f.groups()), "")),
    (rf"careers\.kula\.ai/{SUB}", "Kula", ""),
    (r"jobs\.world\.luccasoftware\.com/([A-Za-z0-9_-]{1,80})", "Lucca", ""),
    (rf"{SUB}\.onlyfy\.jobs", "onlyfy", ""),
    (rf"{SUB}\.prevueaps\.ca", "PrevueAPS", ""),
    (rf"{SUB}\.prospective\.ch", "Prospective", ""),
    (r"([a-z0-9.-]+)/(?:([a-z]{2}(?:-[a-z]{2})?)/)?search-jobs", "Radancy", lambda f: (f"{f[1]}/{f[2] or ''}", "")),
    (r"(web\d{1,4})\.reachmee\.com/ext/(I\d{1,4})/(\d{1,9})/(?:main|job)\?(?=(?:[^#]*&)?site=(\d{1,5}))(?=(?:[^#]*&)?validator=([0-9a-fA-F]{8,64}))[^#]*", "ReachMee", lambda f: ("/".join(f.groups()), "")),
    (r"jobs\.redroverk12\.com/org/(\d{1,9})", "Red Rover", ""),
    (r"apply\.refline\.ch/(\d{4,12})", "Refline", ""),
    (r"jobs\.talentech\.com/([A-Za-z0-9_-]{2,80})", "Talentech", ""),
    (rf"{SUB}\.talent-soft\.com", "Talentsoft", ""),
    (rf"{SUB}\.taleo\.net/careersection/([A-Za-z0-9_+-]{{1,60}})/[a-z]+\.ftl", "Taleo", lambda f: ("/".join(f.groups()), "")),
    (r"(recruitingapp-\d+(?:\.[a-z]{2})?)\.umantis\.com", "Umantis", ""),
    (rf"{SUB}\.varbi\.com", "Varbi", ""),
    (rf"{SUB}\.career\.velorahr\.com/([a-z0-9-]+-\d+)", "VeloraHR", lambda f: ("/".join(f.groups()), "")),
    (rf"{SUB}\.verismo\.hr", "Verismo", ""),
    (r"careers\.werecruit\.io/(?:[a-z]{2}/)?([a-z0-9][a-z0-9-]{2,79})", "WeRecruit", ""),
    (r"www\.workstream\.us/j/([0-9a-f]{8})/([a-z0-9-]{1,80})", "Workstream", lambda f: ("/".join(f.groups()), "")),
)


def from_url(url: str) -> tuple | None:
    """(label, board id, region) for a careers-page link on a system ALFRED knows, else the general reader; None when not a web page."""
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    where = f"{parsed.hostname}{parsed.path}" + (f"?{parsed.query}" if parsed.query else "")
    for pattern, board, region in LINKS:
        found = re.match(pattern + r"(?:[/?#&]|$)", where)
        if found and callable(region):  # the board id has more than one part
            return (board, *region(found))
        if found and found[1].casefold() not in {"www", "api", "app", "jobs", "careers"}:
            return board, found[1], region
    return "Careers page", f"{parsed.hostname}{parsed.path}".rstrip("/")[:300], ""


def board_jobs(board_label: str, slug: str, extra: str = "") -> list:
    """Open roles on one board, by the label stored with a watched company ("Greenhouse", "Workday", ...)."""
    reader = BY_LABEL.get(board_label)
    if reader is None:
        raise BoardUnavailable("api_error")
    return reader(slug, extra)
