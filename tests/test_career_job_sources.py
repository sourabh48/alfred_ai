"""Company job boards on every Career Ops registry system, and the job-site scanners. Synthetic replies, no network."""
import json
from datetime import timedelta
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from alfred_ai.services.public_http import PublicHTTPError, PublicResponse
from apps.career.services import employer_registry, job_scanners, job_sources


def J(payload):
    return PublicResponse(json.dumps(payload).encode(), "application/json")


def X(text):
    return PublicResponse(text.encode(), "application/xml")


def H(text, **headers):
    return PublicResponse(text.encode(), "text/html", headers=headers)


class Web:
    """Answers each exact URL from a table and records what was asked; anything else fails like a missing board."""

    def __init__(self, table, robots=True):
        self.table, self.robots, self.calls = table, robots, []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url not in self.table:
            raise PublicHTTPError("upstream_status")
        return self.table[url]

    def __enter__(self):
        self.patches = [patch.object(job_sources.public_http, "request", side_effect=self.request),
                        patch.object(job_sources.public_http, "robots_txt_allows", return_value=self.robots)]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()


# One synthetic reply per system: (registry label, board id, extra column, {url: reply}, expected first job).
CASES = [
    ("SmartRecruiters", "SynthCo", "", {
        "https://api.smartrecruiters.com/v1/companies/SynthCo/postings?limit=100&offset=0&status=PUBLIC": J({"content": [
            {"id": "77", "name": "Data Engineer", "releasedDate": "2026-12-10T08:00:00Z",
             "location": {"city": "Pune", "country": "in", "remote": True, "hybrid": False}}]})},
     ("Data Engineer", "https://jobs.smartrecruiters.com/SynthCo/77", "Pune, in", "2026-12-10", True)),
    ("Workable", "synthco", "", {
        "https://apply.workable.com/api/v1/widget/accounts/synthco": J({"jobs": [
            {"title": "QA Lead", "shortlink": "https://apply.workable.com/j/ABC", "city": "Delhi", "country": "India",
             "telecommuting": False, "published_on": "2026-12-09"},
            {"title": "QA Lead", "shortlink": "https://apply.workable.com/j/ABC", "city": "Noida", "country": "India"}]})},
     ("QA Lead", "https://apply.workable.com/j/ABC", "Delhi, India", "2026-12-09", False)),
    ("Recruitee", "synthco", "", {
        "https://synthco.recruitee.com/api/offers/": J({"offers": [
            {"title": "Designer", "careers_url": "https://synthco.recruitee.com/o/designer", "location": "Amsterdam",
             "remote": True, "published_at": "2026-12-08 10:00:00 UTC"}]})},
     ("Designer", "https://synthco.recruitee.com/o/designer", "Amsterdam", "2026-12-08", True)),
    ("Breezy HR", "synthco", "", {
        "https://synthco.breezy.hr/json": J([{"name": "Mechanic", "url": "https://synthco.breezy.hr/p/1-mechanic",
                                              "location": {"name": "Austin, TX", "is_remote": False}, "published_date": "2026-12-07T00:00:00Z"}])},
     ("Mechanic", "https://synthco.breezy.hr/p/1-mechanic", "Austin, TX", "2026-12-07", False)),
    ("Pinpoint", "synthco", "", {
        "https://synthco.pinpointhq.com/postings.json": J({"data": [
            {"title": "Tax Manager", "url": "https://synthco.pinpointhq.com/en/postings/1", "location": {"name": "Remote, UK"}}]})},
     ("Tax Manager", "https://synthco.pinpointhq.com/en/postings/1", "Remote, UK", "", True)),
    ("Rippling", "synthco", "", {
        "https://ats.rippling.com/api/v2/board/synthco/jobs?page=0&pageSize=100": J({"items": [
            {"name": "HPC Engineer", "url": "https://ats.rippling.com/synthco/jobs/1",
             "locations": [{"name": "Sunnyvale, CA", "workplaceType": "ON_SITE"}]}]})},
     ("HPC Engineer", "https://ats.rippling.com/synthco/jobs/1", "Sunnyvale, CA", "", False)),
    ("Taleez", "synthco", "", {
        "https://synthco.taleez.com/api/careez": J({"jobs": [{"label": "Technicien", "slug": "technicien-1",
                                                               "location": {"city": "Lyon", "country": "FR"}, "creationDate": "2026-12-06"}]})},
     ("Technicien", "https://taleez.com/apply/technicien-1", "Lyon, FR", "2026-12-06", False)),
    ("ClearCompany", "4361bb05-661a-244a-5a08-a2c460c6ef26", "", {
        "https://careers-api.clearcompany.com/v1/4361bb05-661a-244a-5a08-a2c460c6ef26?pageIndex=0&pageSize=100": J({"results": [
            {"positionTitle": "Quality Technician", "applyLink": "https://synthco.clearcompany.com/careers/jobs/1",
             "locations": [{"city": "Sleepy Eye", "subdivision": "MN", "country": "US", "isRemote": False}], "postedDate": "2026-12-05"},
            {"positionTitle": "Email us", "applyLink": "mailto:jobs@example.test"}]})},
     ("Quality Technician", "https://synthco.clearcompany.com/careers/jobs/1", "Sleepy Eye, MN, US", "2026-12-05", False)),
    ("Oracle Recruiting", "abcd.fa.us2.oraclecloud.com/CX_1", "", {
        "https://abcd.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand="
        "requisitionList.workLocation&finder=findReqs;siteNumber=CX_1,limit=100,sortBy=POSTING_DATES_DESC&limit=100": J({"items": [
            {"requisitionList": [{"Id": "42", "Title": "Clinician", "PrimaryLocation": "Beaverton, OR", "PostedDate": "2026-12-04",
                                  "WorkplaceTypeCode": "ORA_REMOTE"}]}]})},
     ("Clinician", "https://abcd.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/42", "Beaverton, OR", "2026-12-04", True)),
    ("ADP", "synthcareers", "", {
        "https://myjobs.adp.com/public/staffing/v1/career-site/synthcareers": J({"orgoid": "8AA1777110F04039"}),
        "https://myjobs.adp.com/public/staffing/v1/job-requisitions?rb=CareerSite&$top=100&$skip=0": J({"jobRequisitions": [
            {"jobTitle": "Legal Counsel", "reqId": "5001241699500"}]})},
     ("Legal Counsel", "https://myjobs.adp.com/synthcareers/cx/job-details?reqId=5001241699500", "", "", False)),
    ("Teamtailor", "synthco", "", {
        "https://synthco.teamtailor.com/jobs.rss": X(
            '<rss xmlns:tt="https://teamtailor.com/locations"><channel><item><title>Growth Lead</title>'
            '<link>https://synthco.teamtailor.com/jobs/1-growth</link><pubDate>Tue, 15 Dec 2026 10:00:00 +0100</pubDate>'
            '<tt:remoteStatus>fully</tt:remoteStatus><tt:locations><tt:location><tt:city>Southampton</tt:city>'
            '<tt:country>United Kingdom</tt:country></tt:location></tt:locations></item></channel></rss>')},
     ("Growth Lead", "https://synthco.teamtailor.com/jobs/1-growth", "Southampton, United Kingdom", "2026-12-15", True)),
    ("Homerun", "synthco", "", {
        "https://feed.homerun.co/synthco": X(
            '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Manager</title><link rel="alternate" href="https://synthco.homerun.co/manager"/>'
            '<location><name>Amsterdam</name></location><updated>2026-12-03T10:00:00Z</updated></entry></feed>')},
     ("Manager", "https://synthco.homerun.co/manager", "Amsterdam", "2026-12-03", False)),
    ("Personio", "synthco", "com", {
        "https://synthco.jobs.personio.com/xml": X(
            "<workzag-jobs><position><id>2755476</id><name>ERP Consultant</name><office>Remote</office>"
            "<createdAt>2026-12-02T10:00:00+00:00</createdAt></position><position><id>x</id><name>Bad id</name></position></workzag-jobs>")},
     ("ERP Consultant", "https://synthco.jobs.personio.com/job/2755476", "Remote", "2026-12-02", True)),
    ("Phenom", "careers.synthco.test", "", {
        "https://careers.synthco.test/widgets": J({"refineSearch": {"data": {"jobs": [
            {"jobId": "R-1", "title": "Technical Services Manager", "location": "Spencer, Wisconsin", "postedDate": "2026-12-01T00:00:00.000+0000"}]}}})},
     ("Technical Services Manager", "https://careers.synthco.test/global/en/job/R-1/technical-services-manager", "Spencer, Wisconsin", "2026-12-01", False)),
    ("JOIN", "synthco", "", {
        "https://join.com/companies/synthco": H('<script id="island-page-data" type="application/json">{"pageData": {"company": {"id": 99}}}</script>'),
        "https://join.com/candidate-api/graphql": J({"data": {"publicJobs": {"items": [
            {"id": 17048833, "title": "Head of Finance", "createdAt": "2026-11-30T10:00:00Z", "workplaceType": "ONSITE",
             "city": {"cityName": "Berlin", "countryName": "Germany"}}]}}})},
     ("Head of Finance", "https://join.com/companies/synthco/17048833", "Berlin, Germany", "2026-11-30", False)),
    ("ApplicantPro", "synthco", "", {
        "https://synthco.applicantpro.com/jobs/": H("<script>var config = {domainId: '1234'};</script>"),
        "https://synthco.applicantpro.com/core/jobs/1234?getParams=%7B%7D": J({"success": True, "data": {"jobs": [
            {"id": 38585, "title": "Dental Hygienist", "city": "Peoria", "abbreviation": "AZ", "startDateRef": "2026-11-29"}]}})},
     ("Dental Hygienist", "https://synthco.applicantpro.com/jobs/38585", "Peoria, AZ", "2026-11-29", False)),
    ("Cornerstone", "synthco/4/synthco", "", {
        "https://synthco.csod.com/ux/ats/careersite/4/home?c=synthco": H('<script>window.csod = {"token":"eyJsyntheticsyntheticsynthetic.abc"};</script>',
                                                                        **{"Set-Cookie": "cscx=abc; Path=/"}),
        "https://synthco.csod.com/services/x/career-site/v1/search": J({"data": {"requisitions": [
            {"requisitionId": 1786, "displayJobTitle": "Project Manager", "postingEffectiveDate": "12/17/2026",
             "locations": [{"city": "Knoxville", "country": "US"}]}]}})},
     ("Project Manager", "https://synthco.csod.com/ux/ats/careersite/4/home/requisition/1786?c=synthco", "Knoxville, US", "2026-12-17", False)),
    ("Paylocity", "5e330988-de50-42a7-a6fe-ad3f6c014094", "", {
        "https://recruiting.paylocity.com/Recruiting/Jobs/All/5e330988-de50-42a7-a6fe-ad3f6c014094": H(
            '<script>window.pageData = {"Jobs": [{"JobId": 4676314, "JobTitle": "Data Associate", "LocationName": "HQ", '
            '"PublishedDate": "2026-11-18T10:00:00", "IndeedRemoteType": 1}, {"JobId": 5, "JobTitle": "Internal only", "IsInternal": true}]};\n</script>')},
     ("Data Associate", "https://recruiting.paylocity.com/Recruiting/Jobs/Details/4676314", "HQ", "2026-11-18", False)),
    ("JazzHR", "synthco", "", {
        "https://synthco.applytojob.com/apply": H('<ul><li class="list-group-item"><a href="/apply/PJZaeAKg7r/Inside-Sales">Inside Sales Specialist</a>'
                                                   '<span class="location">Remote</span></li><li><a href="https://elsewhere.test/apply/Zzzzzzzz/x">Off site</a></li></ul>')},
     ("Inside Sales Specialist", "https://synthco.applytojob.com/apply/PJZaeAKg7r/Inside-Sales", "Remote", "", False)),
    ("SAP SuccessFactors", "jobs.synthco.test", "", {
        "https://jobs.synthco.test/tile-search-results/?startrow=0": H(
            '<li class="job-tile"><a class="jobTitle-link" href="/job/Pune-Analyst/1/">Analyst</a><div class="location">Pune</div></li>')},
     ("Analyst", "https://jobs.synthco.test/job/Pune-Analyst/1/", "Pune", "", False)),
    ("Avature", "synthco", "", {
        "https://synthco.avature.net/careers/SearchJobs": H('<a href="/careers/JobDetail/Credit-Reporter/1">Credit Reporter</a>')},
     ("Credit Reporter", "https://synthco.avature.net/careers/JobDetail/Credit-Reporter/1", "", "", False)),
    ("PageUp", "621/cw/en", "", {
        "https://careers.pageuppeople.com/621/cw/en/listing/": H(
            '<table><tr><td><a href="/621/cw/en/job/526009/cyber-specialist">Cyber Specialist</a></td><td class="location">Melbourne</td></tr></table>')},
     ("Cyber Specialist", "https://careers.pageuppeople.com/621/cw/en/job/526009/cyber-specialist", "Melbourne", "", False)),
    ("BambooHR", "synthco", "", {
        "https://synthco.bamboohr.com/careers/list": J({"result": [
            {"id": "168", "jobOpeningName": "Field Technician", "location": {"city": None, "state": None},
             "atsLocation": {"country": "Canada", "state": "British Columbia", "city": "Vancouver"}, "isRemote": None, "locationType": "1"},
            {"jobOpeningName": "No id"}]})},
     ("Field Technician", "https://synthco.bamboohr.com/careers/168", "Vancouver, British Columbia, Canada", "", True)),
    ("HiBob", "synthco", "", {
        "https://synthco.careers.hibob.com/api/job-ad": J({"jobAdDetails": [
            {"id": "3f0a9627", "title": "Trainer", "site": "Lisboa", "country": "Portugal", "workspaceTypeId": "office"}]})},
     ("Trainer", "https://synthco.careers.hibob.com/jobs/3f0a9627", "Lisboa, Portugal", "", False)),
    ("Zoho Recruit", "synthco", "eu", {
        "https://synthco.zohorecruit.eu/jobs/Careers": H(
            '<input type="hidden" id="jobs" value="[{&quot;id&quot;:&quot;4122&quot;,&quot;Posting_Title&quot;:&quot;Sales Executive&quot;,'
            '&quot;City&quot;:&quot;Lisboa&quot;,&quot;Country&quot;:&quot;Portugal&quot;,&quot;Date_Opened&quot;:&quot;2026-08-17&quot;,'
            '&quot;Remote_Job&quot;:true,&quot;Publish&quot;:true},{&quot;id&quot;:&quot;9&quot;,&quot;Posting_Title&quot;:&quot;Filled&quot;,'
            '&quot;Is_Locked&quot;:true}]">')},
     ("Sales Executive", "https://synthco.zohorecruit.eu/jobs/Careers/4122", "Lisboa, Portugal", "2026-08-17", True)),
]


class BoardReaderTests(SimpleTestCase):
    def test_every_registry_system_has_a_reader_and_a_careers_link(self):
        self.assertEqual(len(job_sources.READERS), 30)
        systems = {row["board"] for row in employer_registry.boards()}
        self.assertEqual(systems | {"Dayforce"}, set(job_sources.BY_LABEL))  # Dayforce: careers links only, none in the registry
        self.assertGreater(len(employer_registry.boards()), 59000)
        for label in set(job_sources.BY_LABEL) - {"Dayforce"}:
            sample = next(row for row in employer_registry.boards() if row["board"] == label)
            self.assertTrue(label == "ClearCompany" or job_sources.careers_url(label, sample["slug"], sample["region"]).startswith("https://"), label)

    def test_each_system_reads_title_link_place_date_and_remote(self):
        tested = {case[0] for case in CASES} | {"Greenhouse", "Lever", "Ashby", "Workday", "Dayforce"}  # first three: test_career_tools
        self.assertEqual(tested, set(job_sources.BY_LABEL))
        for label, board, extra, table, expected in CASES:
            with self.subTest(label), Web(table):
                jobs = job_sources.board_jobs(label, board, extra)
                first = jobs[0]
                self.assertEqual((first["title"], first["url"], first["location"], first["posted"], first["remote"]), expected)
                self.assertEqual(len(jobs), 1)  # duplicates, internal jobs, bad ids and off-site links are left out

    def test_page_reads_respect_robots_and_post_bodies_are_fixed(self):
        label, board, extra, table, _ = next(case for case in CASES if case[0] == "Paylocity")
        with Web(table, robots=False) as web, self.assertRaises(job_sources.BoardUnavailable) as refused:
            job_sources.board_jobs(label, board, extra)
        self.assertEqual(refused.exception.code, "robots_disallowed")
        self.assertEqual(web.calls, [])
        label, board, extra, table, _ = next(case for case in CASES if case[0] == "Cornerstone")
        with Web(table) as web:
            job_sources.board_jobs(label, board, extra)
        search = web.calls[1][2]
        self.assertEqual(search["headers"]["Authorization"], "Bearer eyJsyntheticsyntheticsynthetic.abc")
        self.assertNotIn("Cookie", search["headers"])  # public_http drops caller cookies; the bearer token is enough
        self.assertEqual((search["json_body"]["careerSiteId"], search["json_body"]["pageNumber"]), (4, 1))

    def test_unsafe_board_ids_and_xml_entities_are_refused(self):
        for label, board in (("Recruitee", "../evil"), ("Workable", "a/b"), ("Oracle Recruiting", "evil.test/CX_1"),
                             ("PageUp", "1/cw/../x"), ("Paylocity", "not-a-guid"), ("SAP SuccessFactors", "evil.test/<x>")):
            with self.subTest(label), Web({}) as web, self.assertRaises(job_sources.BoardUnavailable):
                job_sources.board_jobs(label, board)
            self.assertEqual(web.calls, [])
        bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><workzag-jobs><position><name>&a;</name></position></workzag-jobs>'
        with Web({"https://synthco.jobs.personio.de/xml": X(bomb)}), self.assertRaises(job_sources.BoardUnavailable):
            job_sources.board_jobs("Personio", "synthco")
        with self.assertRaises(job_sources.BoardUnavailable):
            job_sources.board_jobs("Not a system", "synthco")

    def test_workday_is_a_link_because_its_bot_check_refuses_readers(self):
        with Web({}) as web, self.assertRaises(job_sources.BoardUnavailable) as link:
            job_sources.board_jobs("Workday", "osv-chegg/wd5/External")
        self.assertEqual((link.exception.code, web.calls), ("link_only", []))
        self.assertEqual(job_sources.careers_url("Workday", "osv-chegg/wd5/External", "jobs"), "https://osv-chegg.wd5.myworkdayjobs.com/External")
        self.assertEqual(job_sources.careers_url("Workday", "acme/wd3/Careers", "site"), "https://wd3.myworkdaysite.com/recruiting/acme/Careers")

    def test_dayforce_is_a_link_because_its_search_needs_a_session_cookie(self):
        with Web({}) as web, self.assertRaises(job_sources.BoardUnavailable) as link:
            job_sources.board_jobs("Dayforce", "synthco/CANDIDATEPORTAL", "en-US")
        self.assertEqual((link.exception.code, web.calls), ("link_only", []))
        self.assertEqual(job_sources.careers_url("Dayforce", "synthco/CANDIDATEPORTAL", "en-US"),
                         "https://jobs.dayforcehcm.com/en-US/synthco/CANDIDATEPORTAL")

    def test_careers_page_links_name_their_board(self):
        for url, expected in (
                ("https://job-boards.greenhouse.io/synthco/jobs/1", ("Greenhouse", "synthco", "")),
                ("https://job-boards.eu.greenhouse.io/synthco", ("Greenhouse", "synthco", "eu")),
                ("https://jobs.eu.lever.co/synthco", ("Lever", "synthco", "eu")),
                ("https://synthco.bamboohr.com/careers", ("BambooHR", "synthco", "")),
                ("https://synthco.careers.hibob.com/jobs", ("HiBob", "synthco", "")),
                ("https://synthco.zohorecruit.in/jobs/Careers", ("Zoho Recruit", "synthco", "in")),
                ("https://synthco.jobs.personio.com/", ("Personio", "synthco", "com")),
                ("https://jobs.dayforcehcm.com/en-US/synthco/CANDIDATEPORTAL", ("Dayforce", "synthco/CANDIDATEPORTAL", "en-US")),
                ("https://jobs.lever.co/jobs", None), ("http://synthco.bamboohr.com/", None), ("https://synthco.bamboohr.com.evil.test/", None),
                ("https://www.synthco.test/careers", None), ("not a link", None)):
            with self.subTest(url):
                self.assertEqual(job_sources.from_url(url), expected)

    def test_dates_and_places(self):
        self.assertEqual(job_sources.day(1765000000000), "2025-12-06")
        self.assertEqual(job_sources.day("Thu, 17 Dec 2026 22:58:01 GMT"), "2026-12-17")
        self.assertEqual(job_sources.day("7/3/2026"), "2026-07-03")
        self.assertEqual(job_sources.day("Posted 30+ Days Ago"), "")
        self.assertEqual(job_sources.places([{"remote": True}, {"location": "Pune, India"}, {"location": "Bengaluru, India"}, {}]),
                         [{"place": "India", "count": 2}, {"place": "Not stated", "count": 1}, {"place": "Remote", "count": 1}])


# ---- job-site scanners -----------------------------------------------------------------------------------------------

def job(title, url, posted="", remote=False, **extra):
    return {"title": title, "url": url, "location": "", "posted": posted, "remote": remote, **extra}


class ScannerTests(SimpleTestCase):
    def test_search_matches_role_words_filters_dedupes_and_lists_failures(self):
        today = timezone.localdate()
        recent, old = (today - timedelta(days=2)).isoformat(), (today - timedelta(days=40)).isoformat()
        sent = []

        def site_a(query):
            sent.append(query)
            return [job("Senior Data Engineer", "https://a.test/1", recent, True), job("Chef", "https://a.test/2", recent, True),
                    job("Data Engineer II", "https://a.test/3", old, False)]

        def site_b(query):
            return [job("Data Engineer", "https://a.test/1", recent, True)]  # same link as site A

        def broken(query):
            raise PublicHTTPError("timeout")

        scanners = (("A", site_a), ("B", site_b), ("Broken", broken))
        every = job_scanners.search(["Data Engineer"], "", scanners=scanners)
        self.assertEqual(sent, ["Data Engineer"])  # only the role words leave the PC
        self.assertEqual([(r["title"], r["source"]) for r in every["roles"]], [("Senior Data Engineer", "A"), ("Data Engineer II", "A")])
        self.assertEqual(every["failed"], ["Broken"])
        self.assertIn("SEEK (Australia)", [link["site"] for link in every["links"]])
        self.assertEqual(every["places"], [{"place": "Not stated", "count": 1}, {"place": "Remote", "count": 1}])
        narrow = job_scanners.search([], "data engineer", remote_only=True, days=7, scanners=scanners)
        self.assertEqual([r["title"] for r in narrow["roles"]], ["Senior Data Engineer"])
        with self.assertRaises(ValueError):
            job_scanners.search([], " ", scanners=scanners)

    def test_each_scanner_reads_its_feed(self):
        table = {
            "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5": J({"hits": [
                {"title": "Ask HN: Who wants to be hired? (December 2026)", "objectID": "1"},
                {"title": "Ask HN: Who is hiring? (December 2026)", "objectID": "50716606"}]}),
            "https://hn.algolia.com/api/v1/search?tags=comment%2Cstory_50716606&query=python+developer&hitsPerPage=200": J({"hits": [
                {"objectID": "50716700", "parent_id": 50716606, "created_at": "2026-12-01T17:00:00Z",
                 "comment_text": 'SynthCo | Python Developer | Remote (EU) | Full-time<p>Apply at <a href="https:&#x2F;&#x2F;synthco.test&#x2F;jobs">x</a>'},
                {"objectID": "50716701", "parent_id": 50716700, "comment_text": "Reply | not | a job"}]}),
            "https://himalayas.app/jobs/api/search?q=python+developer": J({"jobs": [
                {"title": "Python Developer", "companyName": "Real Synth", "guid": "https://himalayas.app/companies/real-synth/jobs/py",
                 "locationRestrictions": ["India"], "pubDate": 1797094378}]}),
            "https://jobicy.com/api/v2/remote-jobs?count=50&tag=python+developer": J({"jobs": [
                {"jobTitle": "Python Developer", "companyName": "Synth", "url": "https://jobicy.com/jobs/1-py", "jobGeo": "UK",
                 "pubDate": "2026-12-17T13:55:43+00:00"}]}),
            "https://www.workingnomads.com/api/exposed_jobs/": J([
                {"title": "Python Developer", "company_name": "YNAB", "url": "https://www.workingnomads.com/job/go/1/",
                 "location": "Anywhere", "pub_date": "2026-12-17T04:16:56-05:00"}]),
            "https://weworkremotely.com/remote-jobs.rss": X(
                "<rss><channel><item><title>garden3d: Python Developer</title><link>https://weworkremotely.com/remote-jobs/g3d-py</link>"
                "<region>Anywhere in the World</region><pubDate>Thu, 17 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>"),
            "https://4dayweek.io/api/v2/jobs": J({"data": [
                {"title": "Python Developer", "url": "https://4dayweek.io/job/py", "work_arrangement": "remote",
                 "company": {"name": "Genentech"}, "locations": [{"city": "Hillsboro", "country": "United States"}]}]}),
            "https://api.mycareersfuture.gov.sg/v2/search?limit=50&page=0": J({"results": [
                {"title": "Python Developer", "hiringCompany": {"name": "SYNTH PTE. LTD."},
                 "metadata": {"jobDetailsUrl": "https://www.mycareersfuture.gov.sg/job/it/py-1", "newPostingDate": "2026-12-17"}}]}),
            "https://www.python.org/jobs/feed/rss/": X(
                "<rss><channel><item><title>Junior Python Developer, Pandalogic</title><link>https://www.python.org/jobs/8240/</link>"
                "<description>Remote, United States\n&lt;p&gt;More&lt;/p&gt;</description></item></channel></rss>"),
        }
        expected = {
            "Hacker News: Who is hiring": ("Python Developer", "https://synthco.test/jobs", "SynthCo", True),
            "Himalayas": ("Python Developer", "https://himalayas.app/companies/real-synth/jobs/py", "Real Synth", True),
            "Jobicy": ("Python Developer", "https://jobicy.com/jobs/1-py", "Synth", True),
            "Working Nomads": ("Python Developer", "https://www.workingnomads.com/job/go/1/", "YNAB", True),
            "We Work Remotely": ("Python Developer", "https://weworkremotely.com/remote-jobs/g3d-py", "garden3d", True),
            "4 Day Week": ("Python Developer", "https://4dayweek.io/job/py", "Genentech", True),
            "MyCareersFuture (Singapore)": ("Python Developer", "https://www.mycareersfuture.gov.sg/job/it/py-1", "SYNTH PTE. LTD.", False),
            "Python.org jobs": ("Junior Python Developer", "https://www.python.org/jobs/8240/", "Pandalogic", True),
        }
        self.assertEqual(set(expected), {name for name, _ in job_scanners.SCANNERS})
        with Web(table) as web:
            result = job_scanners.search([], "python developer")
        self.assertEqual(result["failed"], [])
        found = {r["source"]: (r["title"], r["url"], r["company"], r["remote"]) for r in result["roles"]}
        self.maxDiff = None
        self.assertEqual(found, expected)
        mcf = next(call for call in web.calls if "mycareersfuture" in call[1])
        self.assertEqual(mcf[2]["json_body"], {"search": "python developer", "sortBy": ["new_posting_date"]})
