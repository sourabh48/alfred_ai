"""Found jobs: one row for a job listed on several sites, with its age; and outcomes by source. Both themes, wide and phone width."""
from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone

from apps.career.models import CareerJobAnalysis
from apps.career.services import job_scanners
from tests import test_l3_know_browser as know
from tests.test_career_job_sources import job
from tests.test_career_matching_acceptance import offline_career


class CareerListingBrowserTests(know.KnowledgeBrowserTests):
    def test_one_row_per_job_and_outcomes(self):
        offline_career(self)
        CareerJobAnalysis.objects.create(user=self.owner, job_title="Engineer", company="Synth", source_name="<i>Synthetic</i> board",
                                         extracted_payload={"application": {"stage": "interview", "history": [{"stage": "applied", "on": "2026-01-01"}]}})
        old = (timezone.localdate() - timedelta(days=60)).isoformat()

        def site(*jobs):
            return lambda query: list(jobs)
        sites = (("Site A", site(job("Data Engineer", "https://a.test/1", old, False, company="Synth Co", location="Pune"),
                                 job("Data Engineer", "https://a.test/2", "", False, company="Synth Co", location="Delhi"))),
                 ("Site B", site(job("Data  engineer", "https://b.test/9", "", False, company="SYNTH CO.", location="Pune, <b>India</b>"),
                                 job("Data Engineer", "https://b.test/7", "", False))))
        self.enterContext(patch.dict(job_scanners.AREAS, {"world": sites}))
        self.login()
        self.browser.get(self.live_server_url + "/career/")
        self.memory_click('[data-source="careerSitesTool"]')
        self.fill(careerSitesQuery="data engineer")
        self.memory_click("#careerSitesSearch")
        self.wait.until(lambda _: "3 jobs from your searches" in self.text("careerJobResults"))
        found = self.text("careerJobResults")
        self.assertIn("Also on Site B (Pune, <b>India</b>)", found)
        self.assertEqual(found.count("Posted over 45 days ago"), 1)
        self.assertEqual(found.count("did not name the employer"), 1)
        self.assertEqual(self.browser.execute_script("return [...document.querySelectorAll('#careerJobResults a')].map(a => a.href).sort()"),
                         ["https://a.test/1", "https://a.test/2", "https://b.test/7", "https://b.test/9"])
        self.look("career-found", "careerJobResults")
        self.memory_click("#careerPatternsLoad")
        self.wait.until(lambda _: "<i>Synthetic</i> board 1 1 1 0" in self.text("careerBySource"))
        self.look("career-sources", "careerBySource")


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(CareerListingBrowserTests)


for _name in dir(know.KnowledgeBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(CareerListingBrowserTests, _name, None)
