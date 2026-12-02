"""UI2-001: the component page and the WCAG contrast of the shared text tokens in both themes. Synthetic account only."""
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase

from alfred_ai.views import DESIGN_TOKENS

CSS = Path(__file__).resolve().parents[1] / "static" / "css"


def block(text, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", text)
    return dict(re.findall(r"--([\w-]+)\s*:\s*([^;]+);", match.group(1)))


def ratio(foreground, background):
    def luminance(colour):
        rgb = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        rgb = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    high, low = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class DesignSystemTests(TestCase):
    def test_contrast_arithmetic(self):
        self.assertAlmostEqual(ratio("#000000", "#ffffff"), 21)

    def test_page_needs_sign_in_and_shows_every_token_and_state(self):
        self.assertEqual(self.client.get("/design-system/").status_code, 302)
        user = get_user_model().objects.create_user("ds_synthetic", password="unused-synthetic-pass-1")
        self.client.force_login(user)
        page = self.client.get("/design-system/")
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        for token in DESIGN_TOKENS:
            self.assertIn(f"var(--alfred-{token})", html)
        for state in ('aria-invalid="true"', "invalid-feedback", " disabled", 'role="status"', "empty-state", "<caption>", "status-bad"):
            self.assertIn(state, html)
        self.assertIn('href="/design-system/"', self.client.get("/settings/").content.decode())

    def test_every_token_is_defined_and_text_tokens_pass_aa_in_both_themes(self):
        light = block((CSS / "style.css").read_text(encoding="utf-8"), ":root")
        dark = block((CSS / "workspace.css").read_text(encoding="utf-8"), 'html[data-theme="dark"]')
        for token in DESIGN_TOKENS:
            self.assertIn(f"alfred-{token}", light)
        # Text on the solid card surface: light cards are white, dark cards are --alfred-surface-strong.
        for name, colours, surface in (("light", light, "#ffffff"), ("dark", dark, dark["alfred-surface-strong"])):
            for text in ("alfred-ink", "alfred-muted"):
                with self.subTest(theme=name, token=text):
                    self.assertGreaterEqual(ratio(colours[text], surface), 4.5)
