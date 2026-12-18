"""Open jobs on a company's own job board, for every system in the Career Ops employer registry (owner 2026-12-18).

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commit fc4f62aa, MIT License, Copyright (c) 2026
Santiago Fernández de Valderrama): the endpoints, fields and quirks of providers/*.mjs for the 26 systems the registry
names. No upstream code is copied. Each reader returns the board's first pages only (ALFRED lists roles, it does not
mirror boards). Free public JSON, RSS, Atom and XML come first; where a system has no free list API (Paylocity, JazzHR,
SAP SuccessFactors, Avature, PageUp, and the first step of JOIN, ApplicantPro and Cornerstone) the page is read only if
its robots.txt allows ALFRED (listed in alfred_ai.services.data_sources.PUBLIC_PAGE_READS).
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


def get(url, *, kinds=JSON, method="GET", **kwargs):
    headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
    return public_http.request(method, url, headers=headers, content_types=kinds, max_bytes=BIG, **kwargs)


def get_json(url, **kwargs):
    try:
        return get(url, **kwargs).json()
    except ValueError:
        raise BoardUnavailable("api_error") from None


def get_xml(url):
    body = get(url, kinds=XML).content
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
    cookies = "; ".join(part.split(";", 1)[0] for part in str(reply.headers.get("Set-Cookie") or reply.headers.get("set-cookie") or "").split(", ")
                        if "=" in part.split(";", 1)[0])
    headers = {"Authorization": f"Bearer {token[1]}", **({"Cookie": cookies} if cookies else {})}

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


# ---- page reads (no free list API) -----------------------------------------------------------------------------------

def _anchors(page_html, base, pattern):
    soup = BeautifulSoup(page_html, "html.parser")
    seen, out = set(), []
    for anchor in soup.find_all("a", href=True):
        url = urljoin(base, anchor["href"])
        if re.search(pattern, urlparse(url).path) and url not in seen and urlparse(url).hostname == urlparse(base).hostname:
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
    return rows(row(anchor.get_text(" "), url) for anchor, url in _anchors(get_page(base), base, r"/careers/JobDetail/"))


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


def careers_url(board_label: str, slug: str, extra: str = "") -> str:
    """The company's careers page on its job system, for a person to open themselves."""
    slug, parts = str(slug or ""), str(slug or "").split("/")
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
    }
    return public_http.normalized_link(pages.get(board_label, lambda: "")()) if board_label in pages else ""


LINK_ONLY = {"Workday"}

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
}
BY_LABEL = {name: reader for name, reader in READERS.values()}


def board_jobs(board_label: str, slug: str, extra: str = "") -> list:
    """Open roles on one board, by the label stored with a watched company ("Greenhouse", "Workday", ...)."""
    reader = BY_LABEL.get(board_label)
    if reader is None:
        raise BoardUnavailable("api_error")
    return reader(slug, extra)
