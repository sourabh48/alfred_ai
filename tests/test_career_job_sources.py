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
    ("Avature", "synthco", "", {
        "https://synthco.avature.net/careers/SearchJobs": H('<a href="/careers/Job-Description/Case-Analyst/2">Case Analyst</a>')},
     ("Case Analyst", "https://synthco.avature.net/careers/Job-Description/Case-Analyst/2", "", "", False)),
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
GUID = "a0c73184-bf37-48f4-9f6d-68b53e151e05"
# Systems outside the registry: found by pasting the careers-page link (first field).
LINK_CASES = [
    ("https://synthco.keka.com/careers", "Keka", "synthco", "", {
        "https://synthco.keka.com/careers": H(f"<script>fetch('/ats/documents/{GUID}/careerportal/x.html')</script>"),
        f"https://synthco.keka.com/careers/api/embedjobs/default/active/{GUID}": J([
            {"id": 7, "title": "Backend Engineer", "jobLocations": [{"city": "Bengaluru", "countryName": "India"}], "publishedOn": "2026-12-10T05:00:00Z"},
            {"id": 8, "title": ""}])},
     ("Backend Engineer", "https://synthco.keka.com/careers/jobdetails/7", "Bengaluru, India", "2026-12-10", False)),
    ("https://synthco.ripplehire.com/candidate/?token=AbCdEf0123456789&source=CAREERSITE", "RippleHire", "synthco/AbCdEf0123456789", "", {
        "https://synthco.ripplehire.com/candidate/candidatejobsearch": J({"jobVoList": [
            {"jobSeq": 55, "jobTitle": "Analyst", "locations": "Pune"}, {"jobSeq": 56}]})},
     ("Analyst", "https://synthco.ripplehire.com/candidate/?token=AbCdEf0123456789&lang=en&source=CAREERSITE#detail/job/55", "Pune", "", False)),
    ("https://synthco.turbohire.co/", "TurboHire", "synthco", "", {
        "https://thapi.azurewebsites.net/api/token/noauth": J({"access_token": "synthetic.anonymous.token"}),
        "https://thapi.azurewebsites.net/api/publicorganizations?accountName=synthco": J({"OrgID": GUID}),
        f"https://thapi.azurewebsites.net/api/careerpagev2/filteredjobs?orgId={GUID}&pageType=0": J({"Result": [
            {"JobId": "j1", "JobTitle": "Plant Head", "Location": json.dumps([{"Address": "Chennai, India"}]), "PublishedDate": "2026-12-01T00:00:00"}]})},
     ("Plant Head", "https://synthco.turbohire.co/job/publicjobs/j1", "Chennai, India", "2026-12-01", False)),
    ("https://jobs.gem.com/synthco", "Gem", "synthco", "", {
        "https://api.gem.com/job_board/v0/synthco/job_posts/": J([
            {"title": "SRE", "absolute_url": "https://jobs.gem.com/synthco/1", "location": {"name": "Remote"}, "first_published_at": "2026-12-03", "location_type": "remote"}])},
     ("SRE", "https://jobs.gem.com/synthco/1", "Remote", "2026-12-03", True)),
    ("https://synthco.hirehive.com/", "HireHive", "synthco", "", {
        "https://synthco.hirehive.com/api/v2/jobs?page=1": J({"items": [
            {"title": "Account Manager", "hosted_url": "https://synthco.hirehive.com/am-1", "location": "Cork", "country": {"name": "Ireland"}, "published_date": "2026-12-04"}]})},
     ("Account Manager", "https://synthco.hirehive.com/am-1", "Cork, Ireland", "2026-12-04", False)),
    ("https://www.careers-page.com/synthco", "Manatal", "synthco", "", {
        "https://api.manatal.com/open/v3/career-page/synthco/jobs/?page=1&page_size=50": J({"results": [
            {"position_name": "Recruiter", "hash": "Q1", "location_display": "Bangkok, Thailand", "is_remote": True}, {"position_name": "No link"}]})},
     ("Recruiter", "https://www.careers-page.com/synthco/job/Q1", "Bangkok, Thailand", "", True)),
    ("https://synthco.traffit.com/career/", "Traffit", "synthco", "", {
        "https://synthco.traffit.com/public/an/list/?limit=50&offset=0": J({"items": [
            {"title": "Tester", "url": "https://synthco.traffit.com/public/an/1", "validStart": 1796083200, "job_location": {"locality": "Kraków", "country": "Poland"}, "remote": "1"}]})},
     ("Tester", "https://synthco.traffit.com/public/an/1", "Kraków, Poland", "2026-12-01", True)),
    ("https://synthco.hire.trakstar.com/", "Trakstar Hire", "synthco", "", {
        "https://jsapi.recruiterbox.com/v1/openings?client_name=synthco&limit=50&offset=0": J({"objects": [
            {"title": "Teacher", "hosted_url": "https://synthco.hire.trakstar.com/jobs/a", "location": {"city": "Austin", "state": "TX", "country": "USA"}, "allows_remote": False}]})},
     ("Teacher", "https://synthco.hire.trakstar.com/jobs/a", "Austin, TX, USA", "", False)),
    ("https://jobs.polymer.co/synthco", "Polymer", "synthco", "", {
        "https://api.polymer.co/v1/hire/organizations/synthco/jobs?page=1": J({"items": [
            {"id": 1001, "title": "PM", "display_location": "Berlin", "published_at": "2026-12-05", "remoteness_pretty": "No remote"}]})},
     ("PM", "https://jobs.polymer.co/synthco/1001", "Berlin", "2026-12-05", False)),
    ("https://app.careerpuck.com/job-board/synthco", "CareerPuck", "synthco", "", {
        "https://api.careerpuck.com/v1/public/job-boards/synthco": J({"jobs": [
            {"title": "Counsel", "publicUrl": "https://app.careerpuck.com/job-board/synthco/job/1", "location": "Houston, TX", "postedAt": "2026-11-13"}]})},
     ("Counsel", "https://app.careerpuck.com/job-board/synthco/job/1", "Houston, TX", "2026-11-13", False)),
    ("https://harri.com/synthco", "Harri", "synthco", "", {
        "https://gateway.harri.com/core/api/v1/profile/slug/synthco": J({"data": {"id": 9}}),
        "https://gateway.harri.com/core/api/v1/harri_search/search_jobs": J({"data": {"results": [
            {"id": 3, "position": {"name": "Chef"}, "locations": [{"city": "London", "country": "UK"}], "publishTime": "2026-12-02"}]}})},
     ("Chef", "https://harri.com/synthco/job/3", "London, UK", "2026-12-02", False)),
    ("https://synthco.eightfold.ai/careers", "Eightfold", "synthco.eightfold.ai/synthco.com", "", {
        "https://synthco.eightfold.ai/api/apply/v2/jobs?domain=synthco.com&start=0&num=10": J({"positions": [
            {"id": 4, "name": "Driver", "location": "Mumbai, India", "t_create": 1796083200, "work_location_option": "onsite"}]})},
     ("Driver", "https://synthco.eightfold.ai/careers/job/4", "Mumbai, India", "2026-12-01", False)),
    (f"https://recruiting.ultipro.ca/SYN1000/JobBoard/{GUID}/", "UKG Pro", f"recruiting.ultipro.ca/SYN1000/JobBoard/{GUID}", "", {
        f"https://recruiting.ultipro.ca/SYN1000/JobBoard/{GUID}/JobBoardView/LoadSearchResults": J({"opportunities": [
            {"Id": "o1", "Title": "Nurse", "Locations": [{"Address": {"City": "Toronto", "State": {"Name": "Ontario"}, "Country": {"Name": "Canada"}}}], "PostedDate": "2026-12-06"}]})},
     ("Nurse", f"https://recruiting.ultipro.ca/SYN1000/JobBoard/{GUID}/OpportunityDetail?opportunityId=o1", "Toronto, Ontario, Canada", "2026-12-06", False)),
    ("https://secure6.saashr.com/ta/6182998.careers?CareersSearch", "UKG Ready", "secure6.saashr.com/6182998", "", {
        "https://secure6.saashr.com/ta/rest/ui/recruitment/companies/%7C6182998/job-requisitions?offset=1&size=100": J({"job_requisitions": [
            {"id": 12, "job_title": "Clerk", "location": {"city": "Boston", "state": "MA", "country": "USA"}, "is_remote_job": True}]})},
     ("Clerk", "https://secure6.saashr.com/ta/6182998.careers?ShowJob=12", "Boston, MA, USA", "", True)),
    ("https://www.synthco.test/careers", "Careers page", "www.synthco.test/careers", "", {
        "https://www.synthco.test/careers": H('<a href="#main">Skip to content</a><a href="/careers/how-we-hire">How we hire</a>'
                                              '<a href="/careers/faq-applying">To the FAQ</a><a href="https://elsewhere.test/jobs/data-chef">Data chef</a>'
                                              '<a href="/careers/senior-welder-12"><h3>Senior Welder</h3><p>Pune</p></a><a href="/careers/senior-welder-12#apply">Senior Welder</a>')},
     ("Senior Welder", "https://www.synthco.test/careers/senior-welder-12", "", "", False)),
]


def next_page(key, value):
    """A page carrying its data the way Next.js streams it."""
    return H(f'<script>self.__next_f.push([1,{json.dumps(json.dumps({key: value})[1:-1])}])</script>')


# The systems added from career-ops 3669d390 (owner 2026-12-23: "complete all"), read by a pasted link.
LINK_CASES += [
    ("https://synthco.applicantstack.com/x/openings", "ApplicantStack", "synthco", "", {
        "https://synthco.applicantstack.com/x/openings": H('<table><tr><td><a href="/x/detail/a1b2">Welder</a></td><td>Pune</td></tr></table><a href="/x/login">Log in</a>')},
     ("Welder", "https://synthco.applicantstack.com/x/detail/a1b2", "Pune", "", False)),
    ("https://synthco.careerplug.com/jobs", "CareerPlug", "synthco", "", {
        "https://synthco.careerplug.com/jobs": H('<a href="/jobs/12"><div class="name">Cook</div><div class="job-location"><span class="sr-only">Place</span>Austin, TX</div></a>')},
     ("Cook", "https://synthco.careerplug.com/jobs/12", "Austin, TX", "", False)),
    ("https://synthco.factorialhr.com.br/", "Factorial", "synthco/com.br", "", {
        "https://synthco.factorialhr.com.br/": H('<a href="/job_posting/analista-7">Analista</a><a href="/about">About</a>')},
     ("Analista", "https://synthco.factorialhr.com.br/job_posting/analista-7", "", "", False)),
    ("https://synthco.hiringthing.com/", "HiringThing", "synthco", "", {
        "https://synthco.hiringthing.com/": H('<div><a href="/job/31/clerk"><h2>Clerk</h2></a><p class="job-location">Boise, ID</p></div>')},
     ("Clerk", "https://synthco.hiringthing.com/job/31/clerk", "Boise, ID", "", False)),
    ("https://synthco.hiringroom.com/jobs", "HiringRoom", "synthco", "", {
        "https://synthco.hiringroom.com/jobs": H('<a href="/jobs/get_vacancy/6af2"><h4 class="name__vacancy">Contador</h4><span class="font-weight-light">Argentina</span></a>')},
     ("Contador", "https://synthco.hiringroom.com/jobs/get_vacancy/6af2", "Argentina", "", False)),
    ("https://careers-synthco.icims.com/jobs/search?ss=1", "iCIMS", "careers-synthco", "", {
        "https://careers-synthco.icims.com/jobs/search?ss=1&in_iframe=1": H(
            '<li><div class="header left"><span class="field-label">Location</span><span>US-TX-Austin</span></div><a href="/jobs/44/pilot/job"><h3>Pilot</h3></a></li>')},
     ("Pilot", "https://careers-synthco.icims.com/jobs/44/pilot/job", "US-TX-Austin", "", False)),
    ("https://synthco.intervieweb.it/it/career", "inRecruiting", "synthco", "", {
        "https://synthco.intervieweb.it/it/career": H('<div><a href="/jobs/geometra-55/it/"><h3>Geometra</h3></a><span title="Azienda">Synth</span><span title="Sede">Torino Italia</span></div>')},
     ("Geometra", "https://synthco.intervieweb.it/jobs/geometra-55/it/", "Torino Italia", "", False)),
    ("https://jobs.jobvite.com/synthco", "Jobvite", "synthco", "", {
        "https://jobs.jobvite.com/synthco?fr=true&nl=1": H('<table><tr><td><a href="/synthco/job/oAb1">Office Manager</a></td><td class="jv-job-list-location">Pune,\n Maharashtra</td></tr></table>')},
     ("Office Manager", "https://jobs.jobvite.com/synthco/job/oAb1", "Pune, Maharashtra", "", False)),
    ("https://jobs.world.luccasoftware.com/synthco", "Lucca", "synthco", "", {
        "https://jobs.world.luccasoftware.com/synthco": H('<li><a href="/synthco/engineer-0123456789ab">Engineer</a><span class="tag palette-glacier">Lyon, France</span></li>')},
     ("Engineer", "https://jobs.world.luccasoftware.com/synthco/engineer-0123456789ab", "Lyon, France", "", False)),
    ("https://apply.refline.ch/123456/search.html", "Refline", "123456", "", {
        "https://apply.refline.ch/123456/search.html?form.buttons.query=1&lang=en": H(
            '<tr><td><a href="/123456/9/pub/1/index.html">PostDoc</a><p class="workplace">Bern</p><p class="published">4.12.2026</p></td></tr>')},
     ("PostDoc", "https://apply.refline.ch/123456/9/pub/1/index.html", "Bern", "2026-12-04", False)),
    ("https://recruitingapp-2698.umantis.com/Jobs/All", "Umantis", "recruitingapp-2698", "", {
        "https://recruitingapp-2698.umantis.com/Jobs/All": H('<a href="/Vacancies/5/Description/2">Nurse</a><a href="/Vacancies/5/Application/New/2">Apply</a>')},
     ("Nurse", "https://recruitingapp-2698.umantis.com/Vacancies/5/Description/2", "", "", False)),
    ("https://synthco.verismo.hr/jobs", "Verismo", "synthco", "", {
        "https://synthco.verismo.hr/jobs": H('<table><tr><td>1</td><td><a href="/jobs/ad/x9">Baker</a></td><td>Oslo</td></tr></table>')},
     ("Baker", "https://synthco.verismo.hr/jobs/ad/x9", "Oslo", "", False)),
    ("https://www.workstream.us/j/0a1b2c3d/synthco", "Workstream", "0a1b2c3d/synthco", "", {
        "https://www.workstream.us/j/0a1b2c3d/synthco/positions": H(
            '<div class="position-card"><a href="/j/0a1b2c3d/synthco/austin-1/crew-0a1b2c3e?locale=en">Crew</a><p class="position-address">Austin, TX</p></div>')},
     ("Crew", "https://www.workstream.us/j/0a1b2c3d/synthco/austin-1/crew-0a1b2c3e?locale=en", "Austin, TX", "", False)),
    ("https://synthco.talent-soft.com/", "Talentsoft", "synthco", "", {
        "https://synthco.talent-soft.com/handlers/offerRss.ashx": X("<rss><channel><item><title>2026-117 - Buyer</title><link>https://synthco.talent-soft.com/o?idOffre=8</link>"
                                                                    "<pubDate>Mon, 21 Dec 2026 10:00:00 Z</pubDate></item></channel></rss>")},
     ("Buyer", "https://synthco.talent-soft.com/o?idOffre=8", "", "2026-12-21", False)),
    ("https://synthco.varbi.com/", "Varbi", "synthco", "", {
        "https://synthco.varbi.com/what:rssfeed/": X("<rss><channel><item><title>Lärare</title><link>https://synthco.varbi.com/en/what:job/jobID:9/</link></item></channel></rss>")},
     ("Lärare", "https://synthco.varbi.com/en/what:job/jobID:9/", "", "", False)),
    ("https://careers.kula.ai/synthco", "Kula", "synthco", "", {
        "https://careers.kula.ai/synthco/feed": X("<rss><channel><item><title>Sales Lead</title><link>https://careers.kula.ai/synthco/9</link>"
                                                  "<location><city>Bengaluru</city><country>India</country></location></item></channel></rss>")},
     ("Sales Lead", "https://careers.kula.ai/synthco/9", "Bengaluru, India", "", False)),
    ("https://synthco.easycruit.com/", "EasyCruit", "synthco", "", {
        "https://synthco.easycruit.com/export/xml/vacancy/list.xml": X(
            '<VacancyList><Vacancy date_start="2026-12-01"><Title>Driver</Title><Title>Sjåfør</Title><VacancyURL>https://synthco.easycruit.com/vacancy/3</VacancyURL>'
            '<Location>Oslo</Location><Country name="Norway"/></Vacancy></VacancyList>')},
     ("Driver", "https://synthco.easycruit.com/vacancy/3", "Oslo, Norway", "2026-12-01", False)),
    ("https://www.comeet.com/jobs/synthco/30.005", "Comeet", "synthco/30.005", "", {
        "https://www.comeet.com/jobs/synthco/30.005": H('<script>COMPANY_POSITIONS_DATA = ' + json.dumps([
            {"name": "PM", "url_comeet_hosted_page": "https://www.comeet.com/jobs/synthco/30.005/pm/1", "location": {"name": "Tel Aviv"}, "time_updated": "2026-12-02T01:00:00Z",
             "workplace_type": "Remote"}]) + ';</script>')},
     ("PM", "https://www.comeet.com/jobs/synthco/30.005/pm/1", "Tel Aviv", "2026-12-02", True)),
    ("https://app.dover.com/jobs/synthco", "Dover", "synthco", "", {
        "https://app.dover.com/api/v1/careers-page-slug/synthco": J({"id": GUID}),
        f"https://app.dover.com/api/v1/careers-page/{GUID}/jobs?limit=300&offset=0": J({"results": [
            {"id": "d1", "title": "Founding Engineer", "locations": [{"location_type": "REMOTE", "location_option": {"display_name": "United States"}}]},
            {"id": "d2", "title": "Sample", "is_sample": True}]})},
     ("Founding Engineer", "https://app.dover.com/apply/synthco/d1", "United States", "", True)),
    ("https://synthco.dvinci-hr.com/de/jobs", "d.vinci", "synthco", "", {
        "https://synthco.dvinci-hr.com/jobPublication/list.json": J([
            {"position": "Mechaniker", "jobPublicationURL": "https://synthco.dvinci-hr.com/de/jobs/5/x", "startDate": "2026-12-03",
             "jobOpening": {"locations": [{"name": "Ulm", "country": {"name": "Germany"}}]}}])},
     ("Mechaniker", "https://synthco.dvinci-hr.com/de/jobs/5/x", "Ulm, Germany", "2026-12-03", False)),
    ("https://careers.flatchr.io/company/synthco", "Flatchr", "synthco", "", {
        "https://careers.flatchr.io/company/synthco.json": J({"items": [
            {"vacancy": {"title": "Technicien", "slug": "k1-tech", "created_at": "2026-12-04", "address": {"locality": "Toulouse", "country": "France"}}},
            {"published": False, "vacancy": {"title": "Brouillon", "slug": "k2"}}]})},
     ("Technicien", "https://careers.flatchr.io/company/synthco/vacancy/k1-tech/", "Toulouse, France", "2026-12-04", False)),
    ("https://jobs.appone.com/synthco", "AppOne", "synthco", "", {
        "https://jobs.appone.com/api/portal/v1/companyjobposts/synthco": J({"jobPosts": [{"jobPostId": 6, "jobTitle": "Mason", "location": "Tulsa, OK", "datePosted": "2026-12-05"}]})},
     ("Mason", "https://apply.appone.com/job/6", "Tulsa, OK", "2026-12-05", False)),
    ("https://app.higherme.com/careers/synthco", "HigherMe", "synthco", "", {
        "https://api.higherme.com/classic/jobs?page=1&limit=100&includes=location,location.brand&filters%5Bbrand.id%5D=synthco": J({"data": [
            {"id": "65f", "attributes": {"title": "Barista", "status": "published"},
             "relations": {"location": {"attributes": {"city": "Boston", "state": {"name": "Massachusetts"}, "country": {"name": "United States"}}}}},
            {"id": "66a", "attributes": {"title": "Old", "status": "closed"}}]})},
     ("Barista", "https://app.higherme.com/jobs/65f", "Boston, Massachusetts, United States", "", False)),
    ("https://synthco.inhire.app/vagas", "InHire", "synthco", "", {
        "https://api.inhire.app/job-posts/public/pages": J({"jobsPage": [
            {"jobId": "i1", "displayName": "Desenvolvedor", "status": "published", "location": "São Paulo", "workplaceType": "Remote"}]})},
     ("Desenvolvedor", "https://synthco.inhire.app/vagas/i1/vaga", "São Paulo", "", True)),
    ("https://candidate.hr-manager.net/vacancies/list.aspx?customer=synthco", "HR Manager", "synthco", "", {
        "https://api.hr-manager.net/JobPortal.svc/synthco/PositionList/json/": J({"Items": [
            {"Name": "Pedagog", "AdvertisementUrlSecure": "https://candidate.hr-manager.net/a?id=1", "WorkPlace": "Aarhus", "Published": "/Date(1796083200000+0100)/"}]})},
     ("Pedagog", "https://candidate.hr-manager.net/a?id=1", "Aarhus", "2026-12-01", False)),
    ("https://jobs.talentech.com/synthco", "Talentech", "synthco", "", {
        "https://jobs.talentech.com/synthco": H(f'<div data-feed="https://careersites-api.talentech.io/feed/{GUID}"></div>'),
        f"https://careersites-api.talentech.io/feed/{GUID}": J([{"title": "Kokk", "job_ad": "https://jobs.talentech.com/ad/1", "location": "Bergen"}])},
     ("Kokk", "https://jobs.talentech.com/ad/1", "Bergen", "", False)),
    ("https://synthco.jibeapply.com/jobs", "Jibe", "synthco", "", {
        "https://synthco.jibeapply.com/api/jobs?page=1&limit=100": J({"jobs": [
            {"data": {"slug": "77", "title": "Analyst", "full_location": "Dallas, Texas", "posted_date": "2026-12-06"}}]})},
     ("Analyst", "https://synthco.jibeapply.com/jobs/77", "Dallas, Texas", "2026-12-06", False)),
    ("https://synthco.prevueaps.ca/jobs/", "PrevueAPS", "synthco", "", {
        "https://synthco.prevueaps.ca/jobs/": H('<div data-domain-id="21"></div>'),
        "https://synthco.prevueaps.ca/core/jobs/21?getParams=%7B%22showDate%22%3A%20true%2C%20%22showLocation%22%3A%20true%2C%20%22showWorkplaceType%22%3A%20true%7D": J(
            {"data": {"jobs": [{"title": "Electrician", "jobUrl": "https://synthco.prevueaps.ca/jobs/3", "jobLocation": "Woodstock, ON"}]}})},
     ("Electrician", "https://synthco.prevueaps.ca/jobs/3", "Woodstock, ON", "", False)),
    ("https://secure.collage.co/jobs/synthco", "Collage", "synthco", "", {
        "https://api.collage.co/v1/positions/synthco": J({"positions": [
            {"title": "Planner", "hostedUrl": "https://secure.collage.co/jobs/synthco/8", "location": ["Toronto", "Remote"], "createdDate": "2026-12-07"}]})},
     ("Planner", "https://secure.collage.co/jobs/synthco/8", "Toronto; Remote", "2026-12-07", False)),
    ("https://jobs.redroverk12.com/org/1651", "Red Rover", "1651", "", {
        "https://api.redroverk12.com/graphql": J({"data": {"jobSeekerSiteUnauthenticated": {"jobPostingSearch": {"results": [
            {"id": "9", "name": "Teacher", "organizationName": "Synth Schools", "location": {"name": "Hill Middle"}, "activePublicOnDateUtc": "2026-12-08T00:00:00Z"},
            {"id": "10", "name": "Closed", "activePublicOnDateUtc": "2026-12-01", "closedOnDateUtc": "2026-12-02"}]}}}})},
     ("Teacher", "https://jobs.redroverk12.com/org/1651/opening/9", "Hill Middle, Synth Schools", "2026-12-08", False)),
    (f"https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html?cid={GUID}&ccId=19000101_000001&lang=en_US", "ADP Workforce Now",
     f"{GUID}/19000101_000001", "", {
        "https://workforcenow.adp.com/mascsr/default/careercenter/public/events/staffing/v1/job-requisitions"
        f"?cid={GUID}&ccId=19000101_000001&$skip=0&$top=20&lang=en_US&locale=en_US": J({"jobRequisitions": [
            {"itemID": "92_1", "requisitionTitle": "Planner", "postDate": "2026-12-09T05:00:00Z", "requisitionLocations": [{"nameCode": {"shortName": "Reno, NV, US"}}],
             "customFieldGroup": {"stringFields": [{"nameCode": {"codeValue": "ExternalJobID"}, "stringValue": "5501"}]}}]})},
     ("Planner", f"https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html?cid={GUID}&ccId=19000101_000001&lang=en_US&type=JS&jobId=5501&jwId=92_1",
      "Reno, NV, US", "2026-12-09", False)),
    ("https://careers.werecruit.io/fr/synthco", "WeRecruit", "synthco", "", {
        "https://careers.werecruit.io/en/synthco": H("<script>window.allOffers = " + json.dumps([
            {"Title": {"fr-fr": "Ingénieur"}, "Url": "https://careers.werecruit.io/en/synthco/offers/i-1", "Address_City": None, "Address_Region": "Mexico",
             "PublicationStartDate": "2026-12-08T00:00:00"}]) + ";</script>")},
     ("Ingénieur", "https://careers.werecruit.io/en/synthco/offers/i-1", "Mexico", "2026-12-08", False)),
    ("https://jobs.deel.com/synthco", "Deel", "synthco", "", {
        "https://jobs.deel.com/synthco": next_page("jobPostings", [{"id": GUID, "title": "Counsel", "createdAt": "2026-12-10T00:00:00Z", "job": {
            "workArrangementEnum": "REMOTE", "jobLocations": [{"location": {"name": "London", "country": {"code": "GB", "name": "United Kingdom"}}}]}}])},
     ("Counsel", f"https://jobs.deel.com/synthco/job-details/{GUID}/overview", "London, United Kingdom", "2026-12-10", True)),
    ("https://synthco.onlyfy.jobs/en", "onlyfy", "synthco", "", {
        "https://synthco.onlyfy.jobs/en": next_page("jobsData", {"data": [
            {"title": "Pilot", "jobAdUrl": "https://synthco.onlyfy.jobs/job/a", "cityName": "Darmstadt", "publishedAt": "2026-12-04T00:00:00Z"}], "meta": {"totalPages": 1}})},
     ("Pilot", "https://synthco.onlyfy.jobs/job/a", "Darmstadt", "2026-12-04", False)),
    ("https://synthco.career.velorahr.com/main-248", "VeloraHR", "synthco/main-248", "", {
        "https://synthco.career.velorahr.com/main-248": next_page("jobOffers", [
            {"clean_title": "Mozo", "offer_url": "https://synthco.career.velorahr.com/main-248/offers/1", "city": "Burgos", "country": "ES", "created_at": "2026-12-11"}])},
     ("Mozo", "https://synthco.career.velorahr.com/main-248/offers/1", "Burgos, ES", "2026-12-11", False)),
    (f"https://jobpage.cvwarehouse.com/?companyGuid={GUID}&lang=nl", "CVWarehouse", GUID, "", {
        f"https://jobpage.cvwarehouse.com/?companyGuid={GUID}&lang=en-US": H(
            '<div data-item-collection data-filter-keywordsearchtitle="System Engineer" data-filter-city="Ghent"><a class="jobLink" data-jobid="71">Open</a></div>')},
     ("System Engineer", f"https://jobpage.cvwarehouse.com/?companyGuid={GUID}&lang=en-US&job=71", "Ghent", "", False)),
    ("https://synthco.prospective.ch/", "Prospective", "synthco", "", {
        "https://synthco.prospective.ch/index.cfm?sprCd=en&wlgo=1&seq=1": H(
            '<div class="platform-item"><p class="itemlist_title"><a href="#" onclick="window.open(\'https://link.synthco.test/?view=1\')">Buyer</a></p>'
            '<p class="itemlist_niederlassung">Zug</p></div>')},
     ("Buyer", "https://link.synthco.test/?view=1", "Zug", "", False)),
    ("https://web103.reachmee.com/ext/I003/304/main?site=5&validator=0a1b2c3d4e&lang=SE", "ReachMee", "web103/I003/304/5/0a1b2c3d4e", "", {
        "https://web103.reachmee.com/ext/I003/304/main?site=5&validator=0a1b2c3d4e&lang=UK": H('<a href="/ext/I003/304/job?site=5&job_id=8">Forester</a><a href="/ext/help">Help</a>')},
     ("Forester", "https://web103.reachmee.com/ext/I003/304/job?site=5&job_id=8", "", "", False)),
    ("https://synthco.career.emply.com/", "Emply", "synthco", "", {
        "https://synthco.career.emply.com/": H("<script>var x = {vacancies: JSON.parse('" + '[{\\"title\\":\\"R\\u00e5dgiver\\",\\"titleAsUrl\\":\\"raadgiver\\",'
                                               '\\"shortId\\":\\"q1\\",\\"location\\":\\"Odense\\",\\"published\\":\\"2026-12-02\\"}]' + "')}</script>")},
     ("Rådgiver", "https://synthco.career.emply.com/ad/raadgiver/q1", "Odense", "2026-12-02", False)),
    ("https://careers.synthco.test/en/search-jobs", "Radancy", "careers.synthco.test/en", "", {
        "https://careers.synthco.test/en/search-jobs": H('<a data-job-id="4" href="/en/job/pune/nurse/1/4"><h2>Nurse</h2><span class="job-location">Pune, India</span></a>')},
     ("Nurse", "https://careers.synthco.test/en/job/pune/nurse/1/4", "Pune, India", "", False)),
    ("https://emp.jobylon.com/companies/1234-synthco/", "Jobylon", "companies/1234", "", {
        "https://cdn.jobylon.com/jobs/companies/1234/embed/v2/": H("/* embed_v2 */ jobs.push({\n id: '9',\n url: 'https://emp.jobylon.com/jobs/9-x/',\n title: 'Chef d\\'équipe',\n"
                                                                    " locations_text: 'Stockholm',\n})")},
     ("Chef d'équipe", "https://emp.jobylon.com/jobs/9-x/", "Stockholm", "", False)),
    ("https://synthco.taleo.net/careersection/ex/jobsearch.ftl", "Taleo", "synthco/ex", "", {
        "https://synthco.taleo.net/careersection/ex/jobsearch.ftl?lang=en": H('<script>var u = "/x?lang=en&portal=101430233";</script>'),
        "https://synthco.taleo.net/careersection/rest/jobboard/searchjobs?lang=en&portal=101430233": J({"requisitionList": [
            {"contestNo": "R55", "column": ["Fitter", '["India-Pune", "India-Goa"]', "Dec 1, 2026"]}]})},
     ("Fitter", "https://synthco.taleo.net/careersection/ex/jobdetail.ftl?job=R55&lang=en", "India-Pune; India-Goa", "", False)),
]


class BoardReaderTests(SimpleTestCase):
    def test_every_registry_system_has_a_reader_and_a_careers_link(self):
        linked = {case[1] for case in LINK_CASES} | {"Dayforce", "Darwinbox"}  # reached by a pasted link, none in the registry
        systems = {row["board"] for row in employer_registry.boards()}
        self.assertEqual((systems | linked, systems & linked), (set(job_sources.BY_LABEL), set()))
        self.assertGreater(len(employer_registry.boards()), 59000)
        for label in systems:
            sample = next(row for row in employer_registry.boards() if row["board"] == label)
            self.assertTrue(label == "ClearCompany" or job_sources.careers_url(label, sample["slug"], sample["region"]).startswith("https://"), label)

    def test_each_system_reads_title_link_place_date_and_remote(self):
        tested = {case[0] for case in CASES} | {case[1] for case in LINK_CASES} | \
            {"Greenhouse", "Lever", "Ashby", "Workday", "Dayforce", "Darwinbox"}  # first three: test_career_tools
        self.assertEqual(tested, set(job_sources.BY_LABEL))
        for label, board, extra, table, expected in CASES + [case[1:] for case in LINK_CASES]:
            with self.subTest(label), Web(table):
                jobs = job_sources.board_jobs(label, board, extra)
                first = jobs[0]
                self.assertEqual((first["title"], first["url"], first["location"], first["posted"], first["remote"]), expected)
                self.assertEqual(len(jobs), 1)  # duplicates, internal jobs, bad ids and off-site links are left out

    def test_a_pasted_link_names_its_system_and_opens_there_again(self):
        for link, label, board, extra, _, _ in LINK_CASES:
            with self.subTest(label):
                self.assertEqual(job_sources.from_url(link), (label, board, extra))
                self.assertTrue(job_sources.careers_url(label, board, extra).startswith("https://"))

    def test_eightfold_uses_the_newer_search_when_the_old_one_refuses(self):
        def answer(method, url, **kwargs):
            if "/api/apply/v2/" in url:
                raise PublicHTTPError("authorization_failed")
            return J({"data": {"positions": [{"id": 1, "name": "Data Engineer", "standardizedLocations": [], "postedTs": 1796083200,
                                              "workLocationOption": "remote", "positionUrl": "/careers/job/1"}]}})
        with patch.object(job_sources.public_http, "request", side_effect=answer):
            found = job_sources.eightfold("careers.synthco.test/synthco.com", query="data engineer")
        self.assertEqual([(j["url"], j["remote"], j["posted"]) for j in found], [("https://careers.synthco.test/careers/job/1", True, "2026-12-01")])

    def test_careers_page_prefers_the_job_data_a_page_publishes(self):
        posting = {"@context": "https://schema.org", "@graph": [{"@type": "JobPosting", "title": "Nurse", "url": "/careers/nurse-1", "datePosted": "2026-12-01",
                   "jobLocationType": "TELECOMMUTE", "jobLocation": {"address": {"addressLocality": "Pune", "addressCountry": {"name": "India"}}}}]}
        page = f'<script type="application/ld+json">{json.dumps(posting)}</script><script type="application/ld+json">broken</script><a href="/careers/other-22">Other</a>'
        with Web({"https://www.synthco.test/careers": H(page)}):
            self.assertEqual(job_sources.board_jobs("Careers page", "www.synthco.test/careers"), [
                {"title": "Nurse", "url": "https://www.synthco.test/careers/nurse-1", "location": "Pune, India", "posted": "2026-12-01", "remote": True}])
        with Web({}, robots=False) as web, self.assertRaises(job_sources.BoardUnavailable):
            job_sources.board_jobs("Careers page", "www.synthco.test/careers")
        self.assertEqual(web.calls, [])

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
                             ("PageUp", "1/cw/../x"), ("Paylocity", "not-a-guid"), ("SAP SuccessFactors", "evil.test/<x>"), ("UKG Pro", "evil.test/SYN1000/JobBoard/" + GUID),
                             ("UKG Ready", "evil.test/1"), ("Keka", "a/b"), ("RippleHire", "synthco/../x"), ("Careers page", "localhost/careers"),
                             ("Radancy", "localhost/en"), ("Radancy", "careers.synthco.test/../x"), ("Comeet", "synthco"), ("Taleo", "a/b/c"), ("Jobvite", "a/b"),
                             ("ReachMee", "evil.test#/I1/2/3/4"),
                             ("Careers page", "evil.test/<x>")):
            with self.subTest(label), Web({}) as web, self.assertRaises(job_sources.BoardUnavailable):
                job_sources.board_jobs(label, board)
            self.assertEqual(web.calls, [])
        bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><workzag-jobs><position><name>&a;</name></position></workzag-jobs>'
        with Web({"https://synthco.jobs.personio.de/xml": X(bomb)}), self.assertRaises(job_sources.BoardUnavailable):
            job_sources.board_jobs("Personio", "synthco")
        with self.assertRaises(job_sources.BoardUnavailable):
            job_sources.board_jobs("Not a system", "synthco")

    def test_a_page_without_its_job_list_is_a_failure_not_an_empty_board(self):
        for label, board, url in (("Comeet", "synthco/30.005", "https://www.comeet.com/jobs/synthco/30.005"), ("Deel", "synthco", "https://jobs.deel.com/synthco"),
                                  ("WeRecruit", "synthco", "https://careers.werecruit.io/en/synthco"), ("Emply", "synthco", "https://synthco.career.emply.com/")):
            with self.subTest(label), Web({url: H("<p>Moved</p>")}), self.assertRaises(job_sources.BoardUnavailable):
                job_sources.board_jobs(label, board)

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

    def test_darwinbox_is_a_link_because_it_refuses_readers(self):
        found = job_sources.from_url("https://synthco.darwinbox.in/ms/candidatev2/main/careers/allJobs")
        self.assertEqual(found, ("Darwinbox", "synthco/main", "in"))
        self.assertIn("Darwinbox", job_sources.LINK_ONLY)
        self.assertEqual(job_sources.careers_url(*found), "https://synthco.darwinbox.in/ms/candidatev2/main/careers/allJobs")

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
                ("https://synthco.bamboohr.com.evil.test/", ("Careers page", "synthco.bamboohr.com.evil.test", "")),
                ("http://synthco.bamboohr.com/", None), ("not a link", None)):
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
        sites = tuple(site for area in job_scanners.AREAS.values() for site in area if site[0] in expected)
        self.assertEqual(set(expected), {name for name, _ in sites})
        with Web(table) as web:
            result = job_scanners.search([], "python developer", scanners=sites)
        self.assertEqual(result["failed"], [])
        found = {r["source"]: (r["title"], r["url"], r["company"], r["remote"]) for r in result["roles"]}
        self.maxDiff = None
        self.assertEqual(found, expected)
        mcf = next(call for call in web.calls if "mycareersfuture" in call[1])
        self.assertEqual(mcf[2]["json_body"], {"search": "python developer", "sortBy": ["new_posting_date"]})

    def test_the_sites_added_with_areas_read_their_feeds(self):
        item = lambda title, link, more="": (f"<rss><channel><item><title>{title}</title><link>{link}</link>{more}"
                                             "<pubDate>Thu, 17 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>")
        q, when = "python+developer", "2026-12-17T10:00:00Z"
        table = {
            "https://internshala.com/jobs_ajax/python-developer-jobs/page-1": J({"internship_list_html":
                '<div class="individual_internship"><a class="job-title-href" href="/job/detail/py-1">Python Developer</a><p class="company-name"> Synth </p>'
                '<p class="locations"><a>Pune</a></p></div>'}),
            f"https://speedrun-talent-network.com/api/v1/jobs?q={q}&per_page=50": J({"jobs": [
                {"title": "Python Developer", "company": "Synth", "url": "https://speedrun.test/1", "location": "SF", "remote": True, "published_at": when}]}),
            "https://startup.jobs/feeds/jobs": X(item("Python Developer at Synth", "https://startup.jobs/1")),
            "https://nodesk.co/remote-jobs/index.xml": X(item("Python Developer at Synth", "https://nodesk.co/1")),
            "https://cryptocurrencyjobs.co/index.xml": X(item("Python Developer at Synth", "https://cryptocurrencyjobs.co/1")),
            "https://jobspresso.co/feed/job_feed/": X(item("Python Developer", "https://jobspresso.co/1", "<creator>Synth&lt;br&gt;Canada</creator>")),
            f"https://www.amazon.jobs/en/search.json?base_query={q}&result_limit=20&sort=recent": J({"jobs": [
                {"title": "Python Developer", "job_path": "/en/jobs/1/py", "normalized_location": "Pune, IND", "posted_date": "December  7, 2026", "company_name": "Synth"}]}),
            "https://www.google.com/about/careers/applications/jobs/feed.xml": X(
                "<jobs><job><title>Python Developer</title><jobid>1</jobid><employer>Synth</employer><published>2026-12-17T01:00:00Z</published><isRemote>Yes</isRemote>"
                "<locations><location><city>Pune</city><country>India</country></location></locations></job><job><title>Chef</title><jobid>2</jobid></job></jobs>"),
            "https://www-api.ibm.com/search/api/v2": J({"hits": {"hits": [{"_source": {
                "title": "Python Developer", "url": "https://careers.ibm.com/careers/JobDetail?jobId=1", "dcdate": "2026-12-01", "field_keyword_05": "India",
                "field_keyword_17": "Remote", "field_keyword_19": "Pune, IN"}}]}}),
            f"https://apply.careers.microsoft.com/api/apply/v2/jobs?domain=microsoft.com&query=python%20developer&start=0&num=10": J({"positions": [{"id": 1, "name": "Python Developer"}]}),
            f"https://explore.jobs.netflix.net/api/apply/v2/jobs?domain=netflix.com&query=python%20developer&start=0&num=10": J({"positions": [{"id": 1, "name": "Python Developer"}]}),
            f"https://careers.epam.com/api/jobs/v2/search/careers-i18n?q={q}&size=50&from=0&lang=en": J({"data": {"jobs": [
                {"name": "Python Developer", "seo": {"url": "/en/vacancy/py_en"}, "city": [{"name": "Pune", "country": {"name": "India"}}], "created_at": when}]}}),
            "https://api.lifeattiktok.com/api/v1/public/supplier/search/job/posts": J({"data": {"job_post_list": [
                {"id": "1", "title": "Python Developer", "city_info": {"en_name": "Dublin", "parent": {"en_name": "Ireland"}}}]}}),
            "https://apply.remote.com/api/public/jobs": J({"jobs": [{"title": "Python Developer", "public_id": "u1", "location": "EMEA", "opened_at": when, "workplace": "remote"}]}),
            f"https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs?was={q}&size=50": J({"ergebnisliste": [
                {"stellenangebotsTitel": "Python Developer", "firma": "Synth", "referenznummer": "1-S", "stellenlokationen": [{"adresse": {"ort": "Berlin"}}]}]}),
            "https://nofluffjobs.com/api/search/posting?region=pl&salaryCurrency=PLN&salaryPeriod=month&pageSize=20": J({"postings": [
                {"title": "Python Developer", "name": "Synth", "url": "py-synth", "location": {"places": [{"city": "Warszawa"}]}, "posted": 1797094378000, "fullyRemote": True}]}),
            "https://justjoin.it/api/candidate-api/offers?itemsCount=50&keywords%5B%5D=python+developer": J({"data": [
                {"title": "Python Developer", "slug": "py-synth", "companyName": "Synth", "city": "Kraków", "workplaceType": "remote", "publishedAt": when}]}),
            "https://landing.jobs/api/v1/jobs?limit=50&offset=0": J([
                {"title": "Python Developer", "url": "https://landing.jobs/at/synth/py", "published_at": when, "remote": True, "locations": [{"city": "Lisbon", "country_code": "PT"}]}]),
            f"https://thehub.io/api/v2/jobsandfeatured?search={q}&page=1": J({"jobs": {"docs": [{"id": "h1", "title": "Python Developer", "isRemote": True, "company": {"name": "Synth"}}]}}),
            "https://remotli.ch/api/v1/jobs?page=1&limit=50&remote=all": J({"jobs": [
                {"jobs": {"title": "Python Developer", "slug": "py", "location": "Zürich", "workMode": "remote", "publishedAt": when}, "companies": {"name": "Synth"}}]}),
            f"https://jobsearch.api.jobtechdev.se/search?q={q}&limit=50": J({"hits": [
                {"headline": "Python Developer", "webpage_url": "https://arbetsformedlingen.se/1", "employer": {"name": "Synth"}, "workplace_address": {"municipality": "Lund"}}]}),
            "https://feeds.itjobs.pt/feed/emprego?limit=50": X(item("Python Developer", "https://www.itjobs.pt/oferta/1",
                "<description>Empresa: Synth&lt;br /&gt;Localidade: Lisboa&lt;br /&gt;Modelo de trabalho: Remoto</description>")),
            f"https://www.getonbrd.com/api/v0/search/jobs?query={q}&per_page=50&expand=%5B%22company%22%5D": J({"data": [
                {"attributes": {"title": "Python Developer", "remote": True, "published_at": 1797094378, "company": {"data": {"attributes": {"name": "Synth", "country": "Chile"}}}},
                 "links": {"public_url": "https://www.getonbrd.com/jobs/1"}}]}),
            "https://solid.jobs/public-api/offers/it?campaign=jobs": J({"jobs": [
                {"title": "Python Developer", "company": "Synth", "url": "https://solid.jobs/o/1/jobs", "locations": ["Kraków"], "validFrom": when, "isRemote": False}]}),
            "https://www.getmanfred.com/api/v2/public/offers?lang=EN": J([
                {"id": 1, "slug": "py", "position": "Python Developer", "status": "ACTIVE", "company": {"name": "Synth"}, "locations": ["Madrid, Spain"], "remotePercentage": 100},
                {"id": 2, "slug": "old", "position": "Python Developer", "status": "CLOSED", "company": {"name": "Synth"}}]),
            f"https://portal.gupy.io/api/job-search/jobs?jobName={q}&limit=50&offset=0": J({"data": [
                {"name": "Python Developer", "careerPageName": "Synth", "jobUrl": "https://synth.gupy.io/job/1", "city": "Recife", "state": "Pernambuco", "publishedDate": when}]}),
            "https://www.higheredjobs.com/rss/categoryFeed.cfm?catID=68": X(item("Python Developer", "https://www.higheredjobs.com/1", "<description>Synth (Austin, TX)</description>")),
            f"https://www.kalibrr.com/kjs/job_board/search?limit=50&offset=0&text={q}": J({"jobs": [
                {"id": 1, "name": "Python Developer", "slug": "py", "company_name": "Synth", "company": {"code": "synth"},
                 "google_location": {"address_components": {"city": "Makati", "country": "Philippines"}}, "activation_date": when}]}),
            f"https://www.yourator.co/api/v4/jobs?page=1&term%5B%5D={q}": J({"payload": {"jobs": [{"name": "Python Developer", "path": "/companies/synth/jobs/1", "location": "Taipei", "company": {"brand": "Synth"}}]}}),
        }
        old = {"Hacker News: Who is hiring", "Himalayas", "Jobicy", "Working Nomads", "We Work Remotely", "4 Day Week", "Python.org jobs", "MyCareersFuture (Singapore)"}
        sites = tuple(site for area in job_scanners.AREAS.values() for site in area if site[0] not in old)
        with Web(table) as web:
            result = job_scanners.search([], "python developer", scanners=sites)
        found = {r["source"]: r for r in result["roles"]}
        self.assertEqual((result["failed"], set(found)), ([], {name for name, _ in sites}))
        self.assertEqual(len(result["roles"]), len(sites))  # Google's chef is left out
        for name, job_row in found.items():
            with self.subTest(name):
                self.assertEqual(job_row["company"], {"IBM": "IBM", "Microsoft": "Microsoft", "Netflix": "Netflix", "EPAM": "EPAM", "TikTok": "TikTok", "Remote": "Remote"}.get(name, "Synth"))
        self.assertEqual((found["Amazon"]["posted"], found["Internshala (India)"]["location"]), ("2026-12-07", "Pune, India"))
        self.assertEqual((found["HigherEdJobs (US)"]["location"], found["Jobspresso"]["location"]), ("Austin, TX", "Canada"))
        self.assertTrue(all(found[n]["remote"] for n in ("IBM", "Google", "ITJobs (Portugal)", "Get on Board (Latin America)", "NoDesk")))
        sent = " ".join(f"{url} {kwargs.get('json_body')}" for _, url, kwargs in web.calls)
        self.assertNotIn("@", sent)  # role words only

    def test_an_unknown_area_is_refused_before_any_site_is_read(self):
        with Web({}) as web, self.assertRaisesRegex(ValueError, "where to look"):
            job_scanners.search([], "python developer", area="moon")
        self.assertEqual(web.calls, [])
