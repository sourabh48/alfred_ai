"""
Investment Portfolio Intelligence Service
Handles PDF imports, portfolio analysis, and market trend suggestions.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from math import isfinite, sqrt
from statistics import pstdev
from typing import Dict, List, BinaryIO
from alfred_ai.services import public_http
from django.core.cache import cache
from django.utils import timezone

from alfred_ai.services import apply_parser_learning, extract_document_text
from alfred_ai.services.upload_limits import document_source
from alfred_ai.services.api_errors import safe_error_details
from apps.integrations.services import verified_intelligence
from apps.integrations.services.verified_intelligence import freshness_snapshot
from apps.investments.money import investment_money, investment_total_float
from apps.investments.models import Investment


AMFI_OPEN_NAV_URL = "https://portal.amfiindia.com/spages/NAVOpen.txt"
AMFI_HISTORY_URL = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
AMFI_CACHE_TTL_SECONDS = 60 * 60 * 8
AMFI_FAILURE_CACHE_TTL_SECONDS = 60 * 15
WATCHLIST_HISTORY_DAYS = 60
# 60 days of every scheme was 48 MB and took about 154 s on 2026-11-27, so it downloads in the background job.
AMFI_HISTORY_MAX_BYTES = 96_000_000
AMFI_HISTORY_SECONDS = 600
AMFI_HISTORY_TTL_SECONDS = 26 * 60 * 60  # refreshed after each twice-daily fund price update
WATCHLIST_TARGET_COUNT = 5
WATCHLIST_MIN_OBSERVATIONS = 18
WATCHLIST_NAV_MAX_AGE_DAYS = 7
WATCHLIST_PROOF_NEWS_LIMIT = 2
WATCHLIST_NAME_EXCLUSIONS = ("IDCW", "DIVIDEND", "BONUS", "UNCLAIMED", "SEGREGATED", "REGULAR", "INTERVAL")
WATCHLIST_NAME_REQUIRED = ("DIRECT", "GROWTH")
# Column positions of the older AMFI layouts, used until a file's own header line names them.
AMFI_LATEST_COLUMNS = {"scheme_code": 0, "isin_growth": 1, "isin_reinvestment": 2, "scheme_name": 3, "nav": 4, "nav_date": 5}
AMFI_HISTORY_COLUMNS = {"scheme_code": 0, "scheme_name": 1, "isin_growth": 2, "isin_reinvestment": 3, "nav": 4, "nav_date": 7}
AMFI_HEADER_FIELDS = {"schemecode": "scheme_code", "schemename": "scheme_name", "navname": "scheme_name", "plan": "plan",
                      "option": "option", "isindivpayout/isingrowth": "isin_growth", "isindivreinvestment": "isin_reinvestment",
                      "netassetvalue": "nav", "date": "nav_date"}
WATCHLIST_FAMILY_MAP = {
    "Large Cap Fund": "equity_core",
    "Flexi Cap Fund": "equity_core",
    "Index Funds": "equity_core",
    "Large & Mid Cap Fund": "equity_core",
    "Value Fund": "equity_core",
    "Contra Fund": "equity_core",
    "Focused Fund": "equity_core",
    "Multi Cap Fund": "equity_satellite",
    "Mid Cap Fund": "equity_satellite",
    "Small Cap Fund": "equity_satellite",
    "Aggressive Hybrid Fund": "hybrid",
    "Balanced Advantage Fund": "hybrid",
    "Multi Asset Allocation": "hybrid",
    "Dynamic Asset Allocation": "hybrid",
    "Gold ETF": "gold",
    "Gold Fund": "gold",
    "Short Duration Fund": "debt",
    "Corporate Bond Fund": "debt",
    "Banking and PSU Fund": "debt",
    "Money Market": "debt",
    "Liquid Fund": "debt",
    "Arbitrage Fund": "debt",
}
# INV-04: a mutual fund's risk weight from its AMFI (SEBI) scheme category; the first word found wins.
# shortcut: a fixed table, not each fund's own SEBI riskometer; the owner reviews these weights at acceptance.
FUND_CATEGORY_RISK = (
    ("SECTORAL", 95), ("THEMATIC", 95), ("SMALL CAP", 90), ("LARGE & MID CAP", 85), ("MID CAP", 90), ("FOF OVERSEAS", 85),
    ("GOLD", 30), ("OVERNIGHT", 10), ("LIQUID", 10), ("MONEY MARKET", 10), ("ARBITRAGE", 20), ("DEBT SCHEME", 20),
    ("HYBRID SCHEME", 60), ("EQUITY SCHEME", 80), ("INDEX FUNDS", 80), ("ETF", 80),
)
# One fund in a consolidated account statement: ISIN, folio, units, NAV, amount invested, value. A scan can drop the gap after the ISIN.
CAS_ROW = re.compile(r"(INF[0-9A-Z]{9})\s*(\d{5,16}(?:/\d{1,3})?)\s+([\d,]*\.?\d+)\s+([\d,]+\.\d+)\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})")


def _isin_ok(isin: str) -> bool:
    """The ISIN check digit (Luhn over the letters as numbers) catches a misread character."""
    digits = "".join(str(int(char, 36)) for char in isin)
    return sum(sum(divmod(int(digit) * (1 + index % 2), 10)) for index, digit in enumerate(reversed(digits))) % 10 == 0


MUTUAL_FUND_RISK = 60  # a fund whose category is unknown or unmapped
# AMFI files index funds and ETFs of bonds under the same category as those of shares; only the name tells them apart.
DEBT_INDEX = re.compile(r"\b(?:G[- ]?SEC|GILT|SDL|BONDS?|T[- ]?BILL|TREASURY|LIQUID|OVERNIGHT|1D RATE|MONEY MARKET|DEBT|IBX)\b")


def _holds_debt(category, scheme_name) -> bool:
    upper = str(category or "").upper()
    return ("INDEX FUND" in upper or "ETF" in upper) and bool(DEBT_INDEX.search(str(scheme_name or "").upper()))


def fund_category_risk(category, scheme_name=""):
    upper = "DEBT SCHEME" if _holds_debt(category, scheme_name) else str(category or "").upper()
    return next((weight for word, weight in FUND_CATEGORY_RISK if word in upper), None)


WATCHLIST_FAMILY_LABELS = {
    "equity_core": "Core equity",
    "equity_satellite": "Higher-beta equity",
    "hybrid": "Balanced allocation",
    "gold": "Gold hedge",
    "debt": "Defensive debt",
}
WATCHLIST_NEWS_QUERY = {
    "equity_core": "India equity mutual fund inflows",
    "equity_satellite": "India midcap mutual fund flows",
    "hybrid": "India balanced advantage fund flows",
    "gold": "India gold ETF inflows",
    "debt": "India debt mutual fund yields",
}


class PortfolioIntelligenceService:
    """ML-powered investment portfolio management and analysis."""

    def parse_portfolio_pdf(self, pdf_file: BinaryIO, user, *, filename: str = "") -> Dict[str, any]:
        """
        Parse investment portfolio from PDF (broker statements, mutual fund statements).
        Supports multiple formats from Groww, Zerodha, etc.
        """
        from .import_review import stage_investment_document
        from django.core.files.base import File
        parsed = self.parse_portfolio_document(pdf_file, user=user, filename=filename)
        if not isinstance(pdf_file, File):
            pdf_file = File(pdf_file, name=filename or getattr(pdf_file, 'name', 'portfolio.pdf'))
        document = stage_investment_document(user=user, parsed=parsed, upload_file=pdf_file)
        return dict(success=True, created=0, updated=0, investments=[], upload_id=document.pk,
            review_url=f'/investments/import-uploads/{document.pk}/review/', parser_status=document.parser_status,
            confidence=document.parse_confidence, broker=document.broker_name, summary=document.summary,
            extracted_text=document.extracted_text, payload=document.extracted_payload)

    def parse_portfolio_document(self, pdf_file: BinaryIO, *, user, filename: str = "") -> Dict[str, any]:
        raw_bytes = document_source(pdf_file)
        extracted = extract_document_text(raw_bytes, filename or getattr(pdf_file, "name", "portfolio.pdf"), ocr_page_limit=12)
        full_text = extracted.text or ""
        broker = self._detect_broker(full_text)

        parsed_investments, layout_review = self._parse_consolidated_statement(full_text)
        consolidated = bool(parsed_investments)
        if consolidated:
            broker = "Consolidated account statement"
        elif layout_review is None:
            parsed_investments, layout_review = self._parse_holdings_table(full_text, broker=broker)
        # OCR diagnostics can be present even when digital text won; use the selected method.
        # A consolidated statement proves each scanned row by its own sums, so it may come from a scan.
        if not consolidated and any(token in extracted.method.lower() for token in ("ocr", "tesseract")):
            parsed_investments = []
            layout_review = {"status": "needs_review", "reason": "OCR table amounts and account identity require source review before import."}
        if not consolidated and layout_review and len(full_text) >= 30000:
            parsed_investments = []
            layout_review = {"status": "needs_review", "reason": "Extraction reached its text bound; review the complete source before import."}
        if layout_review is None:
            if "ZERODHA" in broker.upper():
                parsed_investments = self._parse_zerodha_statement(full_text)
            elif "GROWW" in broker.upper():
                parsed_investments = self._parse_groww_statement(full_text)
            else:
                parsed_investments = self._parse_generic_statement(full_text, broker=broker)

        for item in parsed_investments:
            labelled = bool(layout_review and layout_review.get('status') == 'parsed')
            item['field_status'] = {field: 'extracted' if labelled else 'estimated'
                                    for field in ('invested_amount', 'current_value')}
            item['field_status'].update(asset_type='extracted' if consolidated else 'estimated', annual_return_rate='estimated')
        # Currency stays unresolved unless the owner explicitly enters it in the review.
        account_number = self._extract_account_hint(full_text)
        if layout_review is not None:
            accounts = {item["account_number"] for item in parsed_investments}
            account_number = next(iter(accounts)) if len(accounts) == 1 else ""
        field_names = sorted(
            {
                *[key for item in parsed_investments for key, value in item.items() if value not in ("", None, 0)],
                *([ "broker_name" ] if broker and broker != "Generic" else []),
                *([ "account_number" ] if account_number else []),
            }
        )
        base_confidence = min(0.94, max(0.08, extracted.confidence + (0.12 if parsed_investments else -0.08)))
        confidence, learning_notes = apply_parser_learning(
            user=user,
            scope="investment_document",
            filename=filename or getattr(pdf_file, "name", "portfolio.pdf"),
            detected_type=(broker or "portfolio_statement").lower().replace(" ", "_"),
            text=full_text,
            field_names=field_names,
            confidence=base_confidence,
        )
        if parsed_investments:
            parser_status = "parsed"
        elif full_text.strip() or confidence >= 0.22 or broker != "Generic":
            parser_status = "needs_review"
        else:
            parser_status = "failed"

        notes = [*extracted.notes, *learning_notes]
        if layout_review:
            notes.append(layout_review["reason"])
        summary = (
            f"{len(parsed_investments)} investment position(s) were extracted from the {broker} document."
            if parsed_investments
            else f"The {broker if broker != 'Generic' else 'portfolio'} document was saved, but Alfred could not extract enough structured holdings yet."
        )
        return {
            "broker": broker,
            "confidence": confidence,
            "parser_status": parser_status,
            "parser_notes": " ".join(note for note in notes if note).strip(),
            "extracted_text": full_text,
            "summary": summary,
            "investments": parsed_investments,
            "payload": {
                "broker_name": broker,
                "account_number": account_number,
                "extraction_method": extracted.method,
                "raw_notes": notes[:8],
                "raw_text_excerpt": " ".join(full_text.split())[:600],
                "extraction_review": extracted.review_payload,
                "layout_review": layout_review,
                "investments": parsed_investments,
            },
        }

    def analyze_portfolio_risk(self, user) -> Dict[str, any]:
        """Analyze portfolio risk profile and diversification."""
        investments = list(Investment.objects.filter(user=user).in_rupee_totals())

        if not investments:
            others = sorted(set(Investment.objects.filter(user=user).values_list("currency", flat=True)))
            return {
                "risk_score": 0,
                "risk_level": "UNKNOWN",
                "diversification_score": 0,
                "recommendations": [f"Your holdings are in {', '.join(others)}. These checks add up rupee values and never convert, so they were not run."
                                    if others else "No investments recorded yet."],
            }

        total_value = sum(item.current_value for item in investments)
        unvalued = sum(not item.current_value and item.invested_amount > 0 for item in investments)
        if not total_value:
            return {"risk_score": 0, "risk_level": "UNKNOWN", "diversification_score": 0,
                    "recommendations": ["None of your holdings has a current value recorded, so their risk is not known. Add the values first."]}

        # Calculate asset allocation
        asset_breakdown = {}
        for asset_type, label in Investment.ASSET_TYPES:
            type_value = sum(item.current_value for item in investments if item.asset_type == asset_type)
            if type_value > 0:
                asset_breakdown[label] = {
                    "value": investment_total_float(type_value),
                    "percentage": float(round((type_value / total_value * 100), 2)),
                }

        # Risk scoring (0-100); funds with a known AMFI category replace the one Mutual Fund weight with their own
        funds = self.fund_categories(investments)
        risk_score = self._calculate_portfolio_risk_score(asset_breakdown, total_value)
        if total_value:
            risk_score += sum((fund["weight"] - MUTUAL_FUND_RISK) * float(fund["value"] / total_value) for fund in funds.values())
            risk_score = min(100, max(0, risk_score))
        held = sum(item.asset_type == "mutual_fund" for item in investments)
        risk_basis = ("Fixed checks of what you hold"
                      + (f"; {len(funds)} of {held} funds weighted by their AMFI category" if held else "")
                      + (f"; {unvalued} holding(s) without a current value left out" if unvalued else "")
                      + ". General information, not financial advice.")

        # Diversification score (0-100)
        diversification_score = self._calculate_diversification_score(asset_breakdown)

        # Generate recommendations
        recommendations = self._generate_portfolio_recommendations(
            asset_breakdown, risk_score, diversification_score
        )

        risk_level = self._get_risk_level(risk_score)

        return {
            "risk_score": round(risk_score, 2),
            "risk_level": risk_level,
            "diversification_score": round(diversification_score, 2),
            "total_portfolio_value": investment_total_float(total_value),
            "asset_allocation": asset_breakdown,
            "recommendations": recommendations,
            "risk_basis": risk_basis,
            "fund_categories": [{"id": pk, "category": fund["category"], "weight": fund["weight"]} for pk, fund in funds.items()],
        }

    def fund_categories(self, investments) -> dict:
        """{holding pk: category, weight, value} for funds whose AMFI scheme code has a mapped category; {} when AMFI is unreachable."""
        codes = {item.pk: item for item in investments if item.asset_type == "mutual_fund" and item.amfi_scheme_code}
        if not codes:
            return {}
        from .fund_prices import _latest  # fund_prices imports this module
        try:
            latest = _latest()
        except Exception:  # offline or a bad AMFI file: every fund keeps the one Mutual Fund weight
            return {}
        found = {}
        for pk, item in codes.items():
            row = latest.get(item.amfi_scheme_code) or {}
            category = row.get("category", "")
            weight = fund_category_risk(category, row.get("scheme_name"))
            if weight is not None:
                found[pk] = {"category": category, "weight": weight, "value": item.current_value}
        return found

    def get_market_trends_and_suggestions(self, user) -> Dict[str, any]:
        """
        Build source-backed market context and portfolio suggestions.
        """
        suggestions = []
        evidence = []
        market = verified_intelligence.market_snapshot()
        inflation = verified_intelligence.world_bank_indicator("FP.CPI.TOTL.ZG", "India inflation rate")
        evidence.extend([market.evidence, inflation.evidence])

        market_values = self._market_values(market.payload)
        try:
            raw_inflation = inflation.payload.get("latest_value")
            inflation_value = float(raw_inflation) if not isinstance(raw_inflation, bool) else float("nan")
        except (TypeError, ValueError, OverflowError):
            inflation_value = float("nan")
        if not freshness_snapshot(evidence)["proof_complete"] or market_values is None or not isfinite(inflation_value):
            return {
                "suggestions": [{"type": "source_unavailable", "message": "Market figures could not be read just now, so nothing is said about the market."}],
                "evidence": evidence, "freshness": freshness_snapshot(evidence),
                "last_updated": timezone.now().isoformat(),
            }
        market_return, vix = market_values

        suggestions.append({
            "type": "market_overview",
            "message": (
                f"Shares are {'up' if market_return >= 0 else 'down'} this month: NIFTY {market_return:+.2f}%"
                + (f". The fear index (India VIX) is {vix:.2f}." if vix else ".")
            ),
        })
        if inflation_value:
            suggestions.append({
                "type": "macro_context",
                "message": f"Prices rose {inflation_value:.2f}% in a year. Money that earns less than that buys less over time.",
            })

        mix = self._portfolio_mix(user)
        if mix["unknown_pct"]:
            suggestions.append({"type": "incomplete_exposure", "message":
                f"ALFRED does not know what {mix['unknown_pct']:.1f}% of your money is invested in. "
                "It says nothing about the split until it does."})
        elif any(mix.values()):
            equity_percentage = mix["equity_pct"]
            if equity_percentage > 70:
                suggestions.append({
                    "type": "rebalancing",
                    "message": f"{equity_percentage:.1f}% of your money is in shares. "
                              "Some in deposits, bonds or gold would soften a fall.",
                })
            elif equity_percentage < 25:
                suggestions.append({
                    "type": "rebalancing",
                    "message": f"Only {equity_percentage:.1f}% of your money is in shares. If you will not need it for many years, that may grow slowly.",
                })

        if vix and vix >= 18:
            suggestions.append({
                "type": "volatility",
                "message": "Prices are jumping around more than usual. Small monthly amounts are safer than one large one.",
            })

        # No age-based suggestions: ALFRED records no age, and an assumed one would invent personal advice.
        return {
            "suggestions": suggestions,
            "evidence": evidence,
            "freshness": freshness_snapshot(evidence),
            "last_updated": timezone.now().isoformat(),
        }

    def build_short_horizon_watchlist(self, user) -> Dict[str, any]:
        """
        Build a transparent 1-2 month watchlist from official AMFI NAV data plus
        verified market/news context. This is a watchlist, not a guarantee.
        """
        market = verified_intelligence.market_snapshot()
        latest_nav_report = self._get_amfi_latest_nav_report()
        history_report = (
            self._get_amfi_history_report(days=WATCHLIST_HISTORY_DAYS)
            if latest_nav_report["items"]
            else self._empty_amfi_history_report(
                days=WATCHLIST_HISTORY_DAYS,
                summary="Skipped AMFI history fetch because the latest NAV report is unavailable.",
            )
        )

        evidence = [market.evidence, latest_nav_report["evidence"], history_report["evidence"]]
        market_values = self._market_values(market.payload)
        if not latest_nav_report["items"] or not history_report["series"] or market_values is None or not freshness_snapshot(evidence)["proof_complete"]:
            history_note = "" if not latest_nav_report["items"] or history_report["series"] else history_report["evidence"]["summary"] + " "
            return {
                "available": False,
                "summary": history_note + "Today's market or fund prices could not be read, so there is no list. Your holdings are unchanged.",
                "algorithm": self._watchlist_algorithm_payload(),
                "items": [],
                "evidence": evidence,
                "freshness": self._evidence_freshness(evidence),
                "generated_at": timezone.now().isoformat(),
            }

        portfolio_mix = self._portfolio_mix(user)
        regime = self._market_regime(
            market_return=market_values[0],
            vix=market_values[1],
        )
        ranked = self._rank_watchlist_candidates(
            latest_items=latest_nav_report["items"],
            history_series=history_report["series"],
            market=market.payload,
            regime=regime,
            portfolio_mix=portfolio_mix,
        )
        selected = self._select_watchlist_items(ranked)
        news_payloads = self._watchlist_news_payloads(selected)
        evidence.extend([item["evidence"] for item in news_payloads.values() if item.get("evidence")])
        items = [
            self._serialize_watchlist_item(item, regime=regime, market=market.payload, news_payloads=news_payloads)
            for item in selected
        ]
        summary = (
            f"Built a {regime['label'].replace('_', ' ')} 1-2 month watchlist from official AMFI NAV history, "
            "current market regime, and user portfolio fit. These are ranked watch candidates, not guaranteed gain calls."
        )
        if not items:
            summary = "Watchlist unavailable: no funds have recent, consistent source identities and sufficient distinct historical observations. Recorded holdings are unchanged."
        return {
            "available": bool(items),
            "summary": summary,
            "algorithm": self._watchlist_algorithm_payload(),
            "regime": regime,
            "items": items,
            "evidence": evidence,
            "freshness": self._evidence_freshness(evidence),
            "generated_at": timezone.now().isoformat(),
            "portfolio_fit": portfolio_mix,
        }

    def _detect_broker(self, text: str) -> str:
        """Detect broker from statement text."""
        text_upper = text.upper()
        if "ZERODHA" in text_upper:
            return "Zerodha"
        elif "GROWW" in text_upper:
            return "Groww"
        elif "UPSTOX" in text_upper:
            return "Upstox"
        elif "ANGEL ONE" in text_upper or "ANGEL BROKING" in text_upper:
            return "Angel One"
        if "CONSOLIDATED ACCOUNT STATEMENT" in " ".join(text_upper.split()):  # the registrar, only on its own statement
            if re.search(r"\bCAMS\b", text_upper):
                return "CAMS"
            if re.search(r"\bK-?FIN(?:TECH)?\b", text_upper):
                return "KFintech"
        return "Generic"

    def _get_amfi_latest_nav_report(self) -> dict:
        cache_key = "investments:amfi:latest-open-nav:v3"  # v3: header-read columns
        cached = cache.get(cache_key)
        if cached:
            return cached
        fetched_at = timezone.now()
        try:
            response = public_http.request("GET", AMFI_OPEN_NAV_URL,
                content_types=("text/plain",), max_bytes=8_000_000)
            text = response.content.decode("utf-8-sig", errors="replace")
            items = self._parse_amfi_nav_report(text, history_mode=False)
        except Exception as exc:
            safe_error_details(exc, "AMFI latest NAV report could not be loaded.", logger_name=__name__)
            report = {
                "items": [],
                "evidence": self._external_evidence(
                    source_name="AMFI",
                    source_url=AMFI_OPEN_NAV_URL,
                    summary="AMFI latest NAV report could not be loaded.",
                    fetched_at=fetched_at,
                    ttl_seconds=AMFI_FAILURE_CACHE_TTL_SECONDS,
                    notes="Official AMFI latest NAV fetch failed; short-horizon watchlist degrades to unavailable instead of failing the portfolio dashboard.",
                    status="failed",
                ),
            }
            cache.set(cache_key, report, AMFI_FAILURE_CACHE_TTL_SECONDS)
            return report
        report = {
            "items": items,
            "evidence": self._external_evidence(
                source_name="AMFI",
                source_url=AMFI_OPEN_NAV_URL,
                summary=f"Loaded {len(items)} open-ended fund NAV rows from the latest official AMFI text report.",
                fetched_at=fetched_at,
                ttl_seconds=AMFI_CACHE_TTL_SECONDS,
                notes="Official AMFI latest NAV text report; filtered later to direct-growth shortlist candidates.",
                status="fresh" if items else "failed",
            ),
        }
        # A file that yields no rows (a new layout) is retried like a failed download, not kept for hours.
        cache.set(cache_key, report, AMFI_CACHE_TTL_SECONDS if items else AMFI_FAILURE_CACHE_TTL_SECONDS)
        return report

    def _get_amfi_history_report(self, *, days: int) -> dict:
        """The kept history, else (natively) a background download is queued and the page is told it is on its way."""
        cache_key = f"investments:amfi:history:{days}:v4"
        cached = cache.get(cache_key)
        if cached:
            return cached
        from apps.investments.tasks import download_amfi_history
        if hasattr(download_amfi_history, "queued"):  # the native worker: a page never waits minutes for this file
            if cache.add(f"{cache_key}:queued", 1, timeout=AMFI_HISTORY_SECONDS):
                download_amfi_history.delay(days)
            return self._empty_amfi_history_report(days=days, notes="Queued for the background worker.",
                summary="AMFI's price history (about 50 MB) is downloading in the background. Check again in a few minutes.")
        return self.download_amfi_history_report(days=days)  # tests and non-native runs: the page limits, so it fails fast

    def download_amfi_history_report(self, *, days: int, background: bool = False) -> dict:
        """Download AMFI's history for every scheme and keep only the rows the watchlist and owned funds use.

        Only background jobs pass background=True for the minutes-long limits; a page request keeps the 16 MB / 20 s ones."""
        limits = {"max_bytes": AMFI_HISTORY_MAX_BYTES, "max_seconds": AMFI_HISTORY_SECONDS} if background else {"max_bytes": 16_000_000}
        to_date = timezone.localdate()
        from_date = to_date - timedelta(days=days)
        cache_key = f"investments:amfi:history:{days}:v4"
        fetched_at = timezone.now()
        source_url = f"{AMFI_HISTORY_URL}?frmdt={from_date.strftime('%d-%b-%Y')}&todt={to_date.strftime('%d-%b-%Y')}"
        try:
            response = public_http.request("GET",
                AMFI_HISTORY_URL,
                params={
                    "frmdt": from_date.strftime("%d-%b-%Y"),
                    "todt": to_date.strftime("%d-%b-%Y"),
                },
                content_types=("text/plain", "text/html"), **limits,
            )
            text = response.content.decode("utf-8-sig", errors="replace")
            owned = set(Investment.objects.exclude(amfi_scheme_code="").values_list("amfi_scheme_code", flat=True))
            series = [row for row in self._parse_amfi_nav_report(text, history_mode=True)
                      if row["scheme_code"] in owned or self._candidate_name(row["scheme_name"])]
        except Exception as exc:
            safe_error_details(exc, "AMFI NAV history could not be loaded.", logger_name=__name__)
            report = {
                "series": [],
                "evidence": self._external_evidence(
                    source_name="AMFI",
                    source_url=source_url,
                    summary="AMFI NAV history could not be loaded.",
                    fetched_at=fetched_at,
                    ttl_seconds=AMFI_FAILURE_CACHE_TTL_SECONDS,
                    notes="Official AMFI history fetch failed; short-horizon watchlist degrades to unavailable instead of failing the portfolio dashboard.",
                    status="failed",
                ),
            }
            cache.set(cache_key, report, AMFI_FAILURE_CACHE_TTL_SECONDS)
            return report
        report = {
            "series": series,
            "evidence": self._external_evidence(
                source_name="AMFI",
                source_url=source_url,
                summary=f"Loaded official AMFI NAV history from {from_date.isoformat()} to {to_date.isoformat()} for short-horizon scoring.",
                fetched_at=fetched_at,
                ttl_seconds=AMFI_HISTORY_TTL_SECONDS,
                notes="Official AMFI history endpoint; Alfred uses the latest 60-day NAV window for momentum, drawdown, and volatility math.",
                status="fresh" if series else "failed",
            ),
        }
        cache.set(cache_key, report, AMFI_HISTORY_TTL_SECONDS if series else AMFI_FAILURE_CACHE_TTL_SECONDS)
        return report

    def _empty_amfi_history_report(self, *, days: int, summary: str,
                                   notes="History fetch was skipped after an earlier AMFI dependency failed.") -> dict:
        to_date = timezone.localdate()
        from_date = to_date - timedelta(days=days)
        fetched_at = timezone.now()
        return {
            "series": [],
            "evidence": self._external_evidence(
                source_name="AMFI",
                source_url=f"{AMFI_HISTORY_URL}?frmdt={from_date.strftime('%d-%b-%Y')}&todt={to_date.strftime('%d-%b-%Y')}",
                summary=summary,
                fetched_at=fetched_at,
                ttl_seconds=AMFI_FAILURE_CACHE_TTL_SECONDS,
                notes=notes,
                status="failed",
            ),
        }

    def _parse_amfi_nav_report(self, text: str, *, history_mode: bool) -> list[dict]:
        current_category = ""
        current_house = ""
        rows: list[dict] = []
        # AMFI reorders columns without notice (2026-11 added Plan and Option), so each file's header names them.
        columns = dict(AMFI_HISTORY_COLUMNS if history_mode else AMFI_LATEST_COLUMNS)
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("Scheme Code;"):
                names = [AMFI_HEADER_FIELDS.get(re.sub(r"\s+", "", part).casefold()) for part in line.split(";")]
                found = {field: index for index, field in enumerate(names) if field}
                if {"scheme_code", "scheme_name", "nav", "nav_date"} <= found.keys():
                    columns = found
                continue
            if ";" not in line:
                if "Open Ended Schemes" in line or "Close Ended Schemes" in line:
                    current_category = line
                elif len(line) > 3:
                    current_house = line
                continue
            parts = [part.strip() for part in line.split(";")]
            if not parts[0].isdigit() or len(parts) <= max(columns.values()):
                continue
            nav_value = self._parse_nav(parts[columns["nav"]])
            nav_date = self._parse_amfi_date(parts[columns["nav_date"]])
            if nav_value is None or nav_date is None or nav_date > timezone.localdate():
                continue
            scheme_name = parts[columns["scheme_name"]]
            plan, option = (parts[columns[field]] if field in columns else "" for field in ("plan", "option"))
            if plan and plan.split()[0].casefold() not in scheme_name.casefold():
                # The latest file names only the scheme; the plan and option tell Direct Growth from IDCW or Regular.
                scheme_name = " - ".join(part for part in (scheme_name, plan, option) if part)
            isin = {field: "" if parts[columns[field]] == "-" else parts[columns[field]]
                    for field in ("isin_growth", "isin_reinvestment") if field in columns}
            rows.append(
                {
                    "scheme_code": parts[columns["scheme_code"]],
                    "scheme_name": scheme_name,
                    "fund_house": current_house,
                    "category": current_category,
                    "nav": nav_value,
                    "nav_date": nav_date,
                    "isin_growth": isin.get("isin_growth", ""),
                    "isin_reinvestment": isin.get("isin_reinvestment", ""),
                }
            )
        return rows

    def _rank_watchlist_candidates(self, *, latest_items: list[dict], history_series: list[dict], market: dict, regime: dict, portfolio_mix: dict) -> list[dict]:
        latest_by_code = {}
        conflicting = set()
        today = timezone.localdate()
        for item in latest_items:
            if not self._is_watchlist_candidate(item) or not 0 <= (today - item["nav_date"]).days <= WATCHLIST_NAV_MAX_AGE_DAYS:
                continue
            code = item["scheme_code"]
            if code in latest_by_code and latest_by_code[code] != item:
                conflicting.add(code)
            latest_by_code[code] = item
        for code in conflicting:
            latest_by_code.pop(code, None)
        history_by_code: dict[str, list[dict]] = defaultdict(list)
        for row in history_series:
            if row["scheme_code"] not in latest_by_code:
                continue
            history_by_code[row["scheme_code"]].append(row)

        ranked: list[dict] = []
        for scheme_code, latest in latest_by_code.items():
            series = sorted(history_by_code.get(scheme_code, []), key=lambda item: item["nav_date"])
            # The two AMFI files spell scheme names differently, so the official code and ISINs are the identity.
            identity = ("isin_growth", "isin_reinvestment")
            if any(any(str(row.get(field, "")).casefold() != str(latest.get(field, "")).casefold() for field in identity)
                   or not latest["nav_date"] - timedelta(days=WATCHLIST_HISTORY_DAYS) <= row["nav_date"] <= latest["nav_date"] for row in series):
                continue
            metrics = self._series_metrics(series)
            if metrics is None or metrics["observation_count"] < WATCHLIST_MIN_OBSERVATIONS:
                continue
            if metrics["return_10d_pct"] is None or metrics["return_30d_pct"] is None:
                continue
            if series[-1]["nav_date"] != latest["nav_date"] or series[-1]["nav"] != latest["nav"]:
                continue
            family = self._watchlist_family(latest["category"], latest["scheme_name"])
            if not family:
                continue
            regime_fit = self._regime_fit_score(family, regime["label"])
            diversification_fit = self._diversification_fit_score(family, portfolio_mix)
            score = (
                48
                + (metrics["return_30d_pct"] * 2.6)
                + (metrics["return_10d_pct"] * 1.6)
                + (metrics["max_drawdown_pct"] * 1.15)
                - (metrics["realized_volatility_pct"] * 2.2)
                + regime_fit
                + diversification_fit
            )
            ranked.append(
                {
                    **latest,
                    **metrics,
                    "family": family,
                    "family_label": WATCHLIST_FAMILY_LABELS.get(family, family.replace("_", " ").title()),
                    "market_return_pct": float(market.get("one_month_return_pct") or 0),
                    "india_vix": float(market.get("india_vix") or 0),
                    "regime_fit_score": regime_fit,
                    "diversification_fit_score": diversification_fit,
                    "short_horizon_score": round(max(0.0, min(score, 100.0)), 1),
                }
            )
        ranked.sort(
            key=lambda item: (
                float(item["short_horizon_score"]),
                float(item["return_30d_pct"]),
                float(item["return_10d_pct"]),
            ),
            reverse=True,
        )
        return ranked

    def _select_watchlist_items(self, ranked: list[dict]) -> list[dict]:
        selected: list[dict] = []
        used_ids: set[str] = set()
        used_families: set[str] = set()
        used_houses: set[str] = set()

        for item in ranked:
            if len(selected) >= WATCHLIST_TARGET_COUNT:
                break
            if item["family"] in used_families:
                continue
            if item["fund_house"] and item["fund_house"] in used_houses:
                continue
            selected.append(item)
            used_ids.add(item["scheme_code"])
            used_families.add(item["family"])
            if item["fund_house"]:
                used_houses.add(item["fund_house"])

        for item in ranked:
            if len(selected) >= WATCHLIST_TARGET_COUNT:
                break
            if item["scheme_code"] in used_ids:
                continue
            if item["fund_house"] and item["fund_house"] in used_houses:
                continue
            selected.append(item)
            used_ids.add(item["scheme_code"])
            if item["fund_house"]:
                used_houses.add(item["fund_house"])

        return selected[:WATCHLIST_TARGET_COUNT]

    def _serialize_watchlist_item(self, item: dict, *, regime: dict, market: dict, news_payloads: dict) -> dict:
        outlook_label = self._watchlist_outlook_label(item["short_horizon_score"])
        why = [
            f"30-day NAV trend is {item['return_30d_pct']:.2f}%.",
            f"10-day confirmation trend is {item['return_10d_pct']:.2f}%.",
            f"Largest observed peak-to-trough decline over {item['history_days']} days is {abs(item['max_drawdown_pct']):.2f}%.",
            f"Observation-return volatility (21-observation scale) is {item['realized_volatility_pct']:.2f}%; gaps are not a daily forecast.",
            f"{item['family_label']} currently fits the {regime['label'].replace('_', ' ')} market regime.",
        ]
        proof = [
            {
                "label": "AMFI latest NAV",
                "source_url": AMFI_OPEN_NAV_URL,
                "summary": f"Official AMFI latest NAV is {item['nav']:.4f} as of {item['nav_date'].isoformat()}.",
            },
            {
                "label": "AMFI NAV history",
                "source_url": self._history_proof_url(),
                "summary": (
                    f"Official AMFI history shows 30-day return {item['return_30d_pct']:.2f}%, "
                    f"10-day return {item['return_10d_pct']:.2f}%, and observed-window drawdown {item['max_drawdown_pct']:.2f}%. "
                    f"Observed {item['history_start']} to {item['history_end']}; lookbacks use the latest prior observation."
                ),
            },
        ]
        news_payload = news_payloads.get(item["family"], {})
        news_items = (news_payload.get("payload") or {}).get("items", [])[:WATCHLIST_PROOF_NEWS_LIMIT]
        if news_items:
            proof.append(
                {
                    "label": news_payload["evidence"]["source_name"],
                    "source_url": news_payload["evidence"]["source_url"],
                    "summary": news_items[0].get("title", ""),
                }
            )
        proof.append(
            {
                "label": "Market regime proof",
                "source_url": market.get("source_url", "") or "https://finance.yahoo.com/quote/%5ENSEI/",
                "summary": (
                    f"NIFTY 1-month return is {float(market.get('one_month_return_pct') or 0):.2f}% "
                    f"and India VIX is {float(market.get('india_vix') or 0):.2f}."
                ),
            }
        )
        return {
            "scheme_code": item["scheme_code"],
            "scheme_name": item["scheme_name"],
            "fund_house": item["fund_house"],
            "category": item["category"],
            "family": item["family"],
            "family_label": item["family_label"],
            "nav": float(round(item["nav"], 4)),
            "nav_source_value": str(item["nav"]),
            "nav_date": item["nav_date"].isoformat(),
            "observation_count": item["observation_count"],
            "history_days": item["history_days"],
            "history_start": item["history_start"],
            "history_end": item["history_end"],
            "return_baselines": item["return_baselines"],
            "short_horizon_score": item["short_horizon_score"],
            "outlook_label": outlook_label,
            "return_10d_pct": round(item["return_10d_pct"], 2),
            "return_30d_pct": round(item["return_30d_pct"], 2),
            "return_60d_pct": round(item["return_60d_pct"], 2) if item["return_60d_pct"] is not None else None,
            "max_drawdown_pct": round(item["max_drawdown_pct"], 2),
            "realized_volatility_pct": round(item["realized_volatility_pct"], 2),
            "why_it_ranked": why[:5],
            "proof": proof,
            "caution": "This is a transparent watchlist score for the next 1-2 months, not a guaranteed return signal or a substitute for suitability advice.",
        }

    def _series_metrics(self, series: list[dict]) -> dict | None:
        observations = {}
        for row in series:
            day = row.get("nav_date")
            nav = self._parse_nav(row.get("nav"))
            if type(day) is not date or nav is None or (day in observations and observations[day] != nav):
                return None
            observations[day] = nav
        dates = sorted(observations)
        if len(dates) < 2:
            return None
        navs = [observations[day] for day in dates]
        baselines = {days: next((day for day in reversed(dates) if day <= dates[-1] - timedelta(days=days)), None)
                     for days in (10, 30, 60)}
        for days, day in baselines.items():
            if day is not None and (dates[-1] - day).days - days > WATCHLIST_NAV_MAX_AGE_DAYS:
                baselines[days] = None
        with localcontext() as context:
            context.prec = 28
            returns = {f"return_{days}d_pct": float((navs[-1] / observations[day] - 1) * 100) if day else None
                       for days, day in baselines.items()}
            changes = [float(current / previous - 1) for previous, current in zip(navs, navs[1:])]
            if not all(isfinite(value) for value in changes + [v for v in returns.values() if v is not None]):
                return None
            peak, drawdown = navs[0], Decimal(0)
            for nav in navs:
                peak = max(peak, nav)
                drawdown = min(drawdown, (nav / peak - 1) * 100)
        try:
            volatility = pstdev(changes) * sqrt(21) * 100 if len(changes) >= 2 else 0.0
        except (OverflowError, ValueError):
            return None
        if not isfinite(volatility):
            return None
        return {**returns, "max_drawdown_pct": float(drawdown), "realized_volatility_pct": volatility,
                "observation_count": len(dates), "history_days": (dates[-1] - dates[0]).days,
                "history_start": dates[0].isoformat(), "history_end": dates[-1].isoformat(),
                "return_baselines": {str(days): day.isoformat() if day else None for days, day in baselines.items()}}

    def _portfolio_mix(self, user) -> dict:
        from .fund_look_through import current_class_weights

        amounts = dict.fromkeys(("equity", "debt", "gold", "cash", "reit", "crypto", "unknown"), Decimal(0))
        investments = list(Investment.objects.filter(user=user).in_rupee_totals().only("asset_type", "current_value"))
        total_value = sum(item.current_value for item in investments)
        fund_ids = [item.pk for item in investments if item.asset_type == "mutual_fund" and item.current_value > 0]
        fund_weights = current_class_weights(user, fund_ids, today=timezone.localdate())
        for item in investments:
            if item.asset_type == "mutual_fund":
                weights = fund_weights.get(item.pk, {})
                for asset_class, weight in weights.items():
                    amounts[asset_class] += item.current_value * weight / 100
                amounts["unknown"] += item.current_value * (100 - sum(weights.values())) / 100
            else:
                bucket = "debt" if item.asset_type in Investment.FIXED_INCOME else item.asset_type if item.asset_type in amounts else "unknown"
                amounts[bucket] += item.current_value
        return {f"{bucket}_pct": float(amount * 100 / total_value) if total_value > 0 else 0.0
                for bucket, amount in amounts.items()}

    def _market_regime(self, *, market_return: float, vix: float) -> dict:
        if market_return >= 1.5 and (not vix or vix < 16):
            return {
                "label": "constructive_equity",
                "summary": "The market is rising calmly, so funds spread across many shares score higher.",
            }
        if market_return < -1 or (vix and vix >= 18):
            return {
                "label": "defensive_rotation",
                "summary": "The market is nervous, so gold, debt and balanced funds score higher than share funds.",
            }
        return {
            "label": "balanced_watch",
            "summary": "The market has no clear direction, so balanced and large-company funds score higher.",
        }

    def _regime_fit_score(self, family: str, regime_label: str) -> float:
        matrix = {
            "constructive_equity": {"equity_core": 14, "equity_satellite": 9, "hybrid": 6, "gold": 0, "debt": -2},
            "balanced_watch": {"equity_core": 8, "equity_satellite": 3, "hybrid": 10, "gold": 4, "debt": 5},
            "defensive_rotation": {"equity_core": 2, "equity_satellite": -6, "hybrid": 8, "gold": 12, "debt": 10},
        }
        return float(matrix.get(regime_label, {}).get(family, 0))

    def _diversification_fit_score(self, family: str, portfolio_mix: dict) -> float:
        if portfolio_mix.get("unknown_pct") or not any(portfolio_mix.values()):
            return 0.0
        equity_pct = float(portfolio_mix.get("equity_pct", 0) or 0)
        debt_pct = float(portfolio_mix.get("debt_pct", 0) or 0)
        gold_pct = float(portfolio_mix.get("gold_pct", 0) or 0)
        if family in {"equity_core", "equity_satellite"}:
            if equity_pct >= 70:
                return -6.0
            if equity_pct <= 35:
                return 4.0
            return 0.0
        if family == "gold":
            return 5.0 if gold_pct < 8 else 1.0
        if family == "debt":
            return 5.0 if debt_pct < 20 else 1.0
        if family == "hybrid":
            return 4.0 if equity_pct >= 65 or debt_pct <= 15 else 2.0
        return 0.0

    def _watchlist_news_payloads(self, selected: list[dict]) -> dict:
        payloads = {}
        for family in {item["family"] for item in selected}:
            query = WATCHLIST_NEWS_QUERY.get(family)
            if not query:
                continue
            try:
                insight = verified_intelligence.google_news_search(query, stale_hours=8)
            except Exception:
                continue
            payloads[family] = {"payload": insight.payload, "evidence": insight.evidence}
        return payloads

    def _watchlist_algorithm_payload(self) -> dict:
        return {
            "name": "Transparent short-horizon fund watchlist",
            "window_days": WATCHLIST_HISTORY_DAYS,
            "factors": [
                {"label": "30-day NAV momentum", "effect": "positive"},
                {"label": "10-day confirmation momentum", "effect": "positive"},
                {"label": "Observed-window peak-to-trough drawdown", "effect": "negative"},
                {"label": "Realized volatility", "effect": "negative"},
                {"label": "Current market regime fit", "effect": "positive"},
                {"label": "User portfolio diversification fit", "effect": "positive"},
            ],
            "guardrail": "Research only: NAV dates and prior lookback observations must be within 7 calendar days of their target date, with distinct consistent observations. Missing 60-day coverage stays unavailable; no currency conversion or holding revaluation. No guaranteed returns.",
        }

    def _watchlist_family(self, category: str, scheme_name: str) -> str:
        category_upper = category.upper()
        scheme_upper = scheme_name.upper()
        if "GOLD ETF" in scheme_upper or "GOLD FUND" in scheme_upper:
            return "gold"
        if _holds_debt(category, scheme_name):
            return "debt"
        for keyword, family in WATCHLIST_FAMILY_MAP.items():
            if keyword.upper() in category_upper:
                return family
        return ""

    def _watchlist_outlook_label(self, score: float) -> str:
        if score >= 74:
            return "Constructive"
        if score >= 62:
            return "Watch"
        return "Defensive"

    def _is_watchlist_candidate(self, item: dict) -> bool:
        family = self._watchlist_family(item.get("category", ""), item.get("scheme_name", ""))
        if not family:
            return False
        return self._candidate_name(item.get("scheme_name", ""))

    @staticmethod
    def _candidate_name(scheme_name) -> bool:
        scheme_name = str(scheme_name).upper()
        return (all(token in scheme_name for token in WATCHLIST_NAME_REQUIRED)
                and not any(token in scheme_name for token in WATCHLIST_NAME_EXCLUSIONS))

    def _history_proof_url(self) -> str:
        to_date = timezone.localdate()
        from_date = to_date - timedelta(days=WATCHLIST_HISTORY_DAYS)
        return f"{AMFI_HISTORY_URL}?frmdt={from_date.strftime('%d-%b-%Y')}&todt={to_date.strftime('%d-%b-%Y')}"

    def _external_evidence(
        self,
        *,
        source_name: str,
        source_url: str,
        summary: str,
        fetched_at,
        ttl_seconds: int,
        notes: str = "",
        status: str = "fresh",
    ) -> dict:
        stale_after = fetched_at + timedelta(seconds=ttl_seconds)
        return {
            "source_name": source_name,
            "source_url": source_url,
            "summary": summary,
            "status": status,
            "fetched_at": fetched_at.isoformat(),
            "verified_at": fetched_at.isoformat(),
            "stale_after": stale_after.isoformat(),
            "notes": notes,
        }

    def _evidence_freshness(self, items: list[dict]) -> dict:
        return freshness_snapshot(items)

    def _parse_amfi_date(self, value: str) -> date | None:
        try:
            return datetime.strptime(value.strip(), "%d-%b-%Y").date()
        except Exception:
            return None

    def _parse_nav(self, value) -> Decimal | None:
        try:
            nav = Decimal(str(value))
            if nav.is_finite() and nav > 0 and isfinite(float(nav)) and float(nav) > 0:
                return nav
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            pass
        return None

    def _market_values(self, payload: dict) -> tuple[float, float] | None:
        try:
            raw = [payload.get("one_month_return_pct"), payload.get("india_vix")]
            if any(value is None or isinstance(value, bool) for value in raw):
                return None
            values = tuple(float(value) for value in raw)
            return values if all(isfinite(value) for value in values) and values[1] > 0 else None
        except (TypeError, ValueError, OverflowError):
            return None

    def _parse_zerodha_statement(self, text: str) -> List[Dict]:
        """Parse Zerodha holdings statement."""
        return self._parse_line_items(text, institution="Zerodha")

    def _parse_groww_statement(self, text: str) -> List[Dict]:
        """Parse Groww mutual fund statement."""
        return self._parse_line_items(text, institution="Groww")

    def _parse_generic_statement(self, text: str, *, broker: str = "Generic") -> List[Dict]:
        """Generic parser for unknown formats."""
        parsed = self._parse_line_items(text, institution="" if broker == "Generic" else broker)
        if parsed:
            return parsed
        investments = []
        keywords = ["mutual fund", "equity", "stock", "shares", "nav", "units", "sip"]
        for line in text.split('\n'):
            normalized = " ".join(line.split())
            if not normalized or not any(kw in normalized.lower() for kw in keywords):
                continue
            asset_type = self._guess_asset_type(normalized)
            investments.append({
                "asset_type": asset_type,
                "asset_name": normalized[:120],
                "institution": "" if broker == "Generic" else broker,
                "invested_amount": 0,
                "current_value": 0,
                "account_number": self._extract_account_hint(normalized),
            })
        return investments

    def _parse_holdings_table(self, text: str, *, broker: str):
        """Read labelled money columns; an unsafe table must not fall back to positional guesses."""
        # shortcut: labelled text tables only; expand positional layouts after representative corpus review.
        aliases = {
            # Labels used by common Indian brokers and registrars (Kite/Console, Groww, CAMS/KFintech statements).
            "asset_name": {"symbol", "security", "fund name", "scheme name", "asset name", "instrument", "stock name", "scheme"},
            "invested_amount": {"invested amount", "invested value", "cost value", "investment amount", "invested", "buy value"},
            "current_value": {"current value", "market value", "current amount", "cur. val", "closing value", "present value"},
            "account_number": {"account", "account number", "folio", "folio number", "folio no", "folio no.", "demat account"},
        }
        columns = None
        header_labels = None
        holdings = {}
        source_rows = {}
        total = None
        account = ""
        conflicting_account = False
        fund_table = False

        def review(reason):
            return [], {"status": "needs_review", "reason": reason}

        def amount(value):
            # Currency/units/OCR substitutions are never inferred from a numeric-looking cell.
            # Plain, international (1,234,567) or Indian lakh grouping (12,34,567); anything else is uncertain.
            if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d+)?", value):
                raise ValueError("Uncertain monetary cell")
            return investment_money(value.replace(",", ""))

        for line in text.splitlines():
            if not line.strip():
                continue
            cells = [cell.strip() for cell in re.split(r"\s*\|\s*|\t+| {2,}", line.strip())]
            labels = [" ".join(cell.lower().split()) for cell in cells]
            is_header = any(label in aliases["asset_name"] for label in labels)
            if is_header:
                indices = {name: [i for i, label in enumerate(labels) if label in choices]
                           for name, choices in aliases.items()}
                if any(len(indices[name]) != 1 for name in ("asset_name", "invested_amount", "current_value")) or len(indices["account_number"]) > 1:
                    return review("Table money columns are missing or ambiguous; review the original document.")
                if any(re.search(r"\b(?:currency|denomination|ccy)\b", label) for label in labels):
                    return review("Currency-labelled tables require an approved denomination policy and source review.")
                mapped = {name: values[0] for name, values in indices.items() if values}
                if conflicting_account:
                    return review("Conflicting account headings require source review.")
                if columns is not None and labels != header_labels:
                    return review("Conflicting table headers require source review.")
                columns, width = mapped, len(cells)
                header_labels = labels
                fund_table = bool({"fund name", "scheme name", "scheme"} & set(labels))
                continue
            if columns is None:
                hint = self._extract_account_hint(line)
                if hint:
                    if account and account != hint:
                        conflicting_account = True
                    account = hint
                continue
            if len(cells) != width or total is not None:
                return review("Incomplete table rows or trailing content require source review.")
            name = cells[columns["asset_name"]]
            try:
                invested = amount(cells[columns["invested_amount"]])
                current = amount(cells[columns["current_value"]])
            except ValueError:
                return review("Uncertain table amounts require source review; no holdings were imported.")
            if name.lower() in {"total", "grand total"}:
                total = (invested, current)
                continue
            row_account = cells[columns["account_number"]] if "account_number" in columns else account
            if not re.fullmatch(r"[A-Za-z0-9/-]{6,24}", row_account) or not name or len(name) > 120:  # CAMS folios: 12345678/90
                return review("Missing or unsupported holding/account identity requires source review.")
            item = {"asset_name": name, "asset_type": "mutual_fund" if fund_table else self._guess_asset_type(name),
                    "institution": "" if broker == "Generic" else broker, "account_number": row_account,
                    "invested_amount": cells[columns["invested_amount"]].replace(",", ""),
                    "current_value": cells[columns["current_value"]].replace(",", ""), "annual_return_rate": 0}
            key = (name, row_account)
            if key in source_rows and source_rows[key] != cells:
                return review("Conflicting duplicate holdings require source review.")
            holdings[key] = item
            source_rows[key] = cells
            if len(holdings) > 30:
                return review("Table exceeds the 30-position import bound; review without partial import.")
        if columns is None:
            return None, None
        if not holdings:
            return review("No complete holdings were found in the table.")
        if total is not None and total != tuple(sum((amount(item[field]) for item in holdings.values()), start=investment_money(0))
                                                for field in ("invested_amount", "current_value")):
            return review("Table totals do not reconcile with the holdings; source review is required.")
        return list(holdings.values()), {"status": "parsed", "reason": "Labelled table amounts and account identity extracted; currency is not inferred."}

    def _parse_consolidated_statement(self, text: str):
        """Mutual funds in a CDSL, NSDL, CAMS or KFintech consolidated account statement (CAS), also from a scan.

        A row counts only when the ISIN's check digit is right and units x NAV gives the printed value, and all rows add up to the
        printed grand total. AMFI's own list then gives the fund's full name and scheme code by ISIN."""
        tight = re.sub(r"\s+", "", text).upper()
        if "CONSOLIDATEDACCOUNTSTATEMENT" not in tight:
            return None, None
        number = lambda value: Decimal(value.replace(",", ""))
        rows = [(isin, folio, *map(number, figures)) for isin, folio, *figures in CAS_ROW.findall(text)]
        if not rows:
            return None, None
        review = lambda reason: ([], {"status": "needs_review", "reason": reason})
        if any(not _isin_ok(isin) or abs(units * nav - value) > Decimal("0.05") for isin, _folio, units, nav, _invested, value in rows):
            return review("A fund's units, NAV and value do not agree; check the original statement.")
        total = re.search(r"Grand\s*Total\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})", text, re.IGNORECASE)
        if total is None or tuple(map(number, total.groups())) != (sum(row[4] for row in rows), sum(row[5] for row in rows)):
            return review("The funds that were read do not add up to the statement's grand total; check the original statement.")
        held_on = re.search(r"UNITSHELDASON(\d{2}-\d{2}-\d{4})", tight)
        value_date = datetime.strptime(held_on.group(1), "%d-%m-%Y").date().isoformat() if held_on else None
        funds = {item[field]: item for item in self._get_amfi_latest_nav_report()["items"]
                 for field in ("isin_growth", "isin_reinvestment") if item.get(field)}
        holdings = []
        for isin, folio, units, _nav, invested, value in rows:
            fund = funds.get(isin, {})
            holdings.append({"asset_name": (fund.get("scheme_name") or f"Mutual fund {isin}")[:120], "asset_type": "mutual_fund",
                             "institution": (fund.get("fund_house") or "")[:120], "account_number": folio, "invested_amount": str(invested),
                             "current_value": str(value), "monthly_sip": 0, "currency": "INR", "annual_return_rate": 0,
                             "units": str(units), "amfi_scheme_code": fund.get("scheme_code") or "", "value_date": value_date})
        return holdings, {"status": "parsed", "reason": f"{len(holdings)} fund(s) read; units, NAV, values and the grand total all agree."}

    def _parse_line_items(self, text: str, *, institution: str) -> List[Dict]:
        investments: List[Dict] = []
        seen = set()
        for line in text.splitlines():
            normalized = " ".join(line.split())
            if not normalized or len(normalized) < 6:
                continue
            numeric_values = [item.replace(",", "") for item in re.findall(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?![\w.])", normalized)]
            # Titles, account lines, dates and column headings carry no amount; they are not holdings.
            undated = re.sub(r"\b\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}\b", " ", normalized)
            if len(re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w.])", undated)) < 2 and not re.search(r"(?<![\w.])\d[\d,]*(?:,\d{3}|\.\d+)(?![\w.%])", undated):
                continue
            asset_name = self._extract_asset_name(normalized)
            if not asset_name:
                continue
            asset_type = self._guess_asset_type(normalized)
            invested_amount = 0.0
            current_value = 0.0
            if len(numeric_values) >= 2:
                invested_amount = numeric_values[-2]
                current_value = numeric_values[-1]
            elif len(numeric_values) == 1:
                current_value = numeric_values[0]
            key = (asset_name.lower(), asset_type, self._extract_account_hint(normalized), investment_money(current_value), investment_money(invested_amount))
            if key in seen:
                continue
            seen.add(key)
            investments.append(
                {
                    "asset_type": asset_type,
                    "asset_name": asset_name[:120],
                    "institution": institution,
                    "account_number": self._extract_account_hint(normalized),
                    "invested_amount": invested_amount,
                    "current_value": current_value,
                    "annual_return_rate": 0,
                }
            )
        return investments

    def _extract_asset_name(self, line: str) -> str:
        cleaned = re.sub(r"\b(?:INR|RS\.?|NAV|UNITS|SHARES?|QTY|VALUE|HOLDINGS?)\b|\bRUPEES?(?=\s*\d)|(?<=\d )RUPEES?(?=\s*(?:$|\d))|\u20b9", " ", line, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b\d[\d,]*(?:\.\d{1,2})?\b", " ", cleaned)
        cleaned = " ".join(cleaned.split(" - ")[0].split())
        words = [word for word in cleaned.split() if len(word) > 2]
        if len(words) < 2:
            return ""
        return " ".join(words[:8])

    def _guess_asset_type(self, line: str) -> str:
        lowered = line.lower()
        if re.search(r"\b(?:epf|provident fund)\b", lowered):
            return "ppf" if "public" in lowered else "epf"
        if re.search(r"\bppf\b", lowered):
            return "ppf"
        if re.search(r"\bnps\b|national pension", lowered):
            return "nps"
        # Short words count only on their own: Navin Fluorine is a share, and so is Bondada.
        if re.search(r"mutual fund|scheme|\b(?:nav|sip)\b", lowered):
            return "mutual_fund"
        if any(token in lowered for token in ["gold", "sovereign gold"]):
            return "gold"
        if any(token in lowered for token in ["reit"]):
            return "reit"
        if re.search(r"fixed deposit|\bfd\b", lowered):
            return "fixed_deposit"
        if re.search(r"debt|debenture|\bbonds?\b", lowered):
            return "debt"
        if re.search(r"crypto|\b(?:btc|eth)\b", lowered):
            return "crypto"
        if any(token in lowered for token in ["liquid", "savings", "cash"]):
            return "cash"
        return "equity"

    def _extract_account_hint(self, text: str) -> str:
        # A label word is never the identifier, so "Demat Account: 1208..." does not stop at the word "Account".
        # "UCC" is Upstox's unique client code; Angel One prints "Client Code".
        match = re.search(r"\b(?:folio|account|demat|client|ucc)\b[ \t]*(?:no\.?|number|id|code)?[ \t]*[:#-]?[ \t]*((?!(?:account|folio|demat|client|statement|number|holdings?)\b)[A-Z0-9/-]{6,24})\b", text, re.IGNORECASE)
        return (match.group(1) if match else "").strip()

    def _calculate_portfolio_risk_score(self, asset_breakdown: Dict, total_value: float) -> float:
        """Calculate risk score based on asset allocation."""
        risk_weights = {
            "Equity": 80,
            "Mutual Fund": MUTUAL_FUND_RISK,
            "Crypto": 100,
            "REIT": 50,
            "Debt": 20,
            "Fixed Deposit": 10,
            "EPF": 10,
            "PPF": 10,
            "Gold": 30,
            "Cash / Liquid": 10,
        }

        weighted_risk = 0
        for asset_label, data in asset_breakdown.items():
            weight = risk_weights.get(asset_label, 50)
            weighted_risk += weight * (data["percentage"] / 100)

        return min(100, max(0, weighted_risk))

    def _calculate_diversification_score(self, asset_breakdown: Dict) -> float:
        """Calculate diversification score (higher is better)."""
        if not asset_breakdown:
            return 0

        # Shannon entropy-based diversification
        import math
        entropy = 0
        for data in asset_breakdown.values():
            p = data["percentage"] / 100
            if p > 0:
                entropy -= p * math.log(p)

        # The highest possible entropy: the same share in every asset type
        max_entropy = math.log(len(Investment.ASSET_TYPES))
        return min(100, (entropy / max_entropy) * 100)

    def _generate_portfolio_recommendations(
        self, asset_breakdown: Dict, risk_score: float, div_score: float
    ) -> List[str]:
        """Generate actionable portfolio recommendations."""
        recommendations = []

        if div_score < 32.5:
            recommendations.append(
                "Most of your money is in one or two kinds of investment. Spreading it over more kinds lowers the harm any one of them can do."
            )

        if risk_score > 75:
            recommendations.append(
                "High-risk portfolio. Consider adding debt or gold to balance risk."
            )

        if risk_score < 25:
            recommendations.append(
                "Mostly lower-risk holdings by these fixed weights. Whether that suits you depends on when you need the money."
            )

        equity_pct = asset_breakdown.get("Equity", {}).get("percentage", 0)
        if equity_pct > 80:
            recommendations.append(
                f"Equity allocation is {equity_pct:.1f}%. Reduce concentration risk by diversifying."
            )

        if not recommendations:
            recommendations.append("These checks found nothing to flag. They look only at your recorded holdings, not your loans, cash or goals.")

        return recommendations

    def _get_risk_level(self, risk_score: float) -> str:
        """Convert risk score to risk level."""
        if risk_score < 25:
            return "LOW"
        elif risk_score < 50:
            return "MODERATE"
        elif risk_score < 75:
            return "HIGH"
        else:
            return "VERY HIGH"

# Singleton instance
portfolio_intelligence_service = PortfolioIntelligenceService()
