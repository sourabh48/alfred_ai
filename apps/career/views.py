import os
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.generics import ListAPIView, RetrieveUpdateAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from alfred_ai.services.api_parsing import TextJSONParser as JSONParser
from rest_framework.pagination import PageNumberPagination
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from alfred_ai.services import record_parser_learning
from alfred_ai.services.api_errors import safe_error_response
from alfred_ai.services.materialized_cache import materialize_payload
from alfred_ai.services.upload_privacy import purge_uploaded_file_after_extraction
from apps.expenses.models import BankAccount
from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
from apps.integrations.services import verified_intelligence
from apps.integrations.services.verified_intelligence import freshness_snapshot
from apps.loans.models import Loan
from apps.reports.services import operational_logging_service
from .models import CareerJobAnalysis, CareerProfile, CareerResume
from .serializers import CareerJobAnalysisSerializer, CareerOpportunitySerializer, CareerProfileSerializer, CareerProjectionScenarioSerializer, CareerResumeSerializer
from .services import build_employment_income_signals, build_projection_simulation, build_salary_projection, job_intelligence, resume_intelligence
from .services.job_intelligence import ROBOTS_REFUSED_MESSAGE, ROBOTS_UNREADABLE_MESSAGE, JobPostingSnapshot
from .services import application_book, application_kit, application_tracker, evaluation, posting_checks
from .services.resume_intelligence import RESUME_FILE_EXTENSIONS, ParsedResume, experience_from_cv


def _career_error_response(exc, message, *, field="detail", status_code=status.HTTP_400_BAD_REQUEST):
    return safe_error_response(exc, message, logger_name=__name__, field=field, status_code=status_code)


def _get_profile(user):
    profile, _ = CareerProfile.objects.get_or_create(
        user=user,
        defaults={
            "role": "Profile pending",
            "experience_years": 0,
            "skills": "",
            "last_salary": getattr(user, "monthly_income", 0) or 0,
            "salary_currency": getattr(user, "income_currency", None),  # FIN-15: the copied amount keeps its currency
        },
    )
    return profile


def _selected_resume(request):
    resumes = CareerResume.objects.filter(user=request.user)
    resume_id = request.data.get("resume_id")
    if resume_id in (None, ""):
        return resumes.order_by("-created_at", "-id").first()
    resume_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(resume_id)
    return get_object_or_404(resumes, pk=resume_id)


def _resume_payload_from_profile(profile) -> dict:
    return {
        "role": profile.role,
        "experience_years": profile.experience_years,
        "skills": [item.strip() for item in (profile.skills or "").split(",") if item.strip()],
    }


def _study_recommendations_payload(profile, latest_resume=None, latest_analysis=None, openings=None) -> dict:
    resume_payload = latest_resume.extracted_payload if latest_resume else _resume_payload_from_profile(profile)
    return job_intelligence.build_study_recommendations(
        profile,
        resume_payload,
        latest_analysis=latest_analysis,
        openings=openings or [],
    )


def _compensation_benchmark_payload(user, profile, *, openings=None, openings_evidence=None, latest_analysis=None, latest_resume=None, income_signals: dict | None = None, country: str = "", state: str = "") -> dict:
    role = profile.role if profile.role and profile.role != "Profile pending" else (latest_resume.extracted_payload.get("role", "") if latest_resume else "")
    filter_location = ", ".join(part for part in [state, country] if part)
    location = filter_location or getattr(user, "city", "") or getattr(latest_analysis, "location", "")
    resolved_income_signals = income_signals or build_employment_income_signals(user=user, latest_resume=latest_resume, profile=profile)
    snapshot_payload = ((getattr(latest_analysis, "extracted_payload", {}) or {}).get("job_snapshot", {}) if latest_analysis else {}) or {}
    job_snapshot = None
    if latest_analysis and snapshot_payload:
        job_snapshot = job_intelligence.parse_recruiter_message(
            " ".join(
                str(item)
                for item in [
                    snapshot_payload.get("title", ""),
                    snapshot_payload.get("company", ""),
                    snapshot_payload.get("location", ""),
                ]
                if item
            )
        )
        job_snapshot.job_url = latest_analysis.job_url
        job_snapshot.apply_url = latest_analysis.apply_url or latest_analysis.job_url
        job_snapshot.company = snapshot_payload.get("company", "") or job_snapshot.company
        job_snapshot.title = snapshot_payload.get("title", "") or job_snapshot.title
        job_snapshot.location = snapshot_payload.get("location", "") or job_snapshot.location
        job_snapshot.required_skills = snapshot_payload.get("required_skills", []) or job_snapshot.required_skills
        job_snapshot.experience_years = float(snapshot_payload.get("experience_years") or job_snapshot.experience_years or 0)
        job_snapshot.salary_min = float(snapshot_payload.get("salary_min") or 0)
        job_snapshot.salary_max = float(snapshot_payload.get("salary_max") or 0)
        job_snapshot.salary_currency = snapshot_payload.get("salary_currency", "")
        job_snapshot.salary_period = snapshot_payload.get("salary_period", "")
        job_snapshot.source_kind = snapshot_payload.get("source_kind", "job_page")
        job_snapshot.source_name = latest_analysis.source_name or job_snapshot.source_name
    return job_intelligence.compensation_benchmark(
        role=role,
        location=location,
        openings=openings or [],
        job_snapshot=job_snapshot,
        openings_evidence=openings_evidence,
        current_income_annual=float(resolved_income_signals.get("annualized_compensation", 0) or 0),
        snapshot_observed_at=latest_analysis.created_at if job_snapshot else None,
    )


def _clamp(value: float, lower: float = 0.0, upper: float = 100.0) -> float:
    return max(lower, min(upper, value))


def _career_projection_payload(user, profile, macro: dict | None = None, *, latest_resume=None, income_signals: dict | None = None) -> dict:
    macro = macro or verified_intelligence.macro_context()
    return build_salary_projection(user, profile, macro=macro, latest_resume=latest_resume, income_signals=income_signals)


def _career_timing_payload(user, profile, market: dict, latest_analysis=None, latest_resume=None, income_signals: dict | None = None) -> dict:
    today = timezone.localdate()
    resolved_income_signals = income_signals or build_employment_income_signals(user=user, latest_resume=latest_resume, profile=profile)
    baseline = resolve_canonical_financial_baseline(user)
    monthly_income = float(baseline.get("monthly_income", 0) or 0)
    liquid_cash = float(baseline.get("liquid_cash", 0) or 0)
    monthly_loan_emi = float(baseline.get("recurring_emi_burden", 0) or 0)
    total_fixed_load = float(baseline.get("fixed_obligations", 0) or 0)
    emergency_months = float(baseline.get("liquid_runway_months", 0) or 0)
    fixed_load_ratio = float(baseline.get("debt_burden_ratio", 0) or 0)
    market_risk = float(market.get("risk_score", 0) or 0)
    available_fit = latest_analysis.available_fit_score if latest_analysis else None
    fit_score = float(available_fit or 0)

    # Unknown is not zero risk. Without recorded income, fresh market evidence for a recorded role and a scored job
    # comparison there is nothing to measure, so no readiness number, window or go/hold advice is given.
    missing = []
    if monthly_income <= 0:
        missing.append("your income and bank balances")
    if (market.get("measured") is False or "risk_score" not in market  # no role recorded: the market was never scored
            or not freshness_snapshot(market.get("evidence") or [])["proof_complete"]):
        missing.append("fresh job-market evidence for your role")
    if available_fit is None:
        missing.append("a job comparison with a fit score")
    if missing:
        return {
            "readiness_score": None,
            "readiness_level": "insufficient_evidence",
            "window_start": None,
            "window_end": None,
            "next_review_date": (today + timedelta(days=30)).isoformat(),
            "summary": "ALFRED cannot judge career timing yet. It still needs " + ", ".join(missing) + ".",
            "next_step": "Add what is missing and this view fills in. Until then ALFRED gives no readiness score and no go or hold advice.",
            "signals": [],
            "blockers": [f"Missing: {item}." for item in missing],
            "moves": [],
            "missing_evidence": missing,
            "income_source_summary": resolved_income_signals.get("source_summary", ""),
            "financial_baseline": baseline,
        }

    readiness_score = _clamp(
        100
        - market_risk
        + min(emergency_months * 9, 28)
        + max(fit_score - 60, 0) * 0.45
        + (6 if 0 < fixed_load_ratio <= 40 else 0)
        - (16 if emergency_months < 2 else (8 if emergency_months < 4 else 0))
        - (8 if fixed_load_ratio >= 55 else 0)
    )

    if readiness_score >= 72:
        readiness_level = "favorable"
        window_start = today
        window_end = today + timedelta(days=90)
        summary = "Current conditions support a calculated career move if the role quality is strong."
        next_step = "You can push for external interviews, internal role changes, or salary negotiations in this window."
    elif readiness_score >= 52:
        readiness_level = "build"
        window_start = today + timedelta(days=45)
        window_end = today + timedelta(days=180)
        summary = "Build a little more buffer and close visible fit gaps before taking the bigger career risk."
        next_step = "Use the next review window to raise cash runway, strengthen the resume, and improve job-fit before switching."
    else:
        readiness_level = "guarded"
        window_start = today + timedelta(days=120)
        window_end = today + timedelta(days=365)
        summary = "Large career risk is better delayed until financial runway or market conditions improve."
        next_step = "Prioritize stability, savings, and targeted upskilling before attempting a high-risk move."

    moves = [
        {
            "label": "Job switch",
            "status": "go" if readiness_score >= 72 and fit_score >= 65 else ("prepare" if readiness_score >= 52 else "hold"),
            "note": "Best used when runway and role-fit are both strong enough to absorb a slower search cycle.",
        },
        {
            "label": "Promotion or compensation ask",
            "status": "go" if readiness_score >= 58 else "prepare",
            "note": "Lower financial risk than quitting, so this can usually happen earlier than a full switch.",
        },
        {
            "label": "Skill upgrade or certification",
            "status": "go",
            "note": "This is the safest risk to take because it improves leverage even in a weaker market.",
        },
        {
            "label": "Freelance or side-income bet",
            "status": "go" if emergency_months >= 6 and market_risk < 55 else ("prepare" if emergency_months >= 3 else "hold"),
            "note": "Best taken only when your liquid buffer can protect your base monthly obligations.",
        },
    ]

    signals = [
        f"Liquid runway is {emergency_months:.1f} months.",
        f"Fixed monthly load is {fixed_load_ratio:.1f}% of income.",
        f"External market risk is {market_risk:.0f}/100.",
        f"Latest rule-based job-fit is {fit_score:.0f}/100, not a hiring probability.",
    ]
    blockers = []
    if emergency_months < 3:
        blockers.append("Increase liquid runway before making a high-volatility move.")
    if market_risk >= 55:
        blockers.append("Hiring conditions are still elevated-risk for this role.")
    if fit_score < 65:
        blockers.append("Close the visible skill or experience gaps before treating the matched role as a target.")
    if not blockers:
        blockers.append("No major blocker is dominant right now, but keep evidence and runway under review.")

    return {
        "readiness_score": round(readiness_score, 1),
        "readiness_level": readiness_level,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "next_review_date": (today + timedelta(days=30)).isoformat(),
        "summary": summary,
        "next_step": next_step,
        "signals": signals,
        "blockers": blockers[:4],
        "moves": moves,
        "income_source_summary": resolved_income_signals.get("source_summary", ""),
        "financial_baseline": baseline,
    }


def _career_data_pipeline_payload(profile, latest_resume, latest_analysis, projection, market, career_timing) -> dict:
    resume_payload = latest_resume.extracted_payload if latest_resume else {}
    job_payload = latest_analysis.extracted_payload if latest_analysis else {}
    manual_skill_count = len([item for item in (profile.skills or "").split(",") if item.strip()])
    evidence_count = len([item for item in [*(projection.get("evidence") or []), *(market.get("evidence") or [])] if item])
    latest_fit = latest_analysis.available_fit_score if latest_analysis else None

    return {
        "collection": [
            f"Manual profile inputs: role '{profile.role}', {profile.experience_years:.1f} years experience, and {manual_skill_count} listed skills.",
            (
                f"Latest resume upload '{latest_resume.file_name}' with parser status {latest_resume.get_parser_status_display().lower()} and confidence {latest_resume.parse_confidence * 100:.0f}%."
                if latest_resume
                else "No resume upload is currently available, so the profile is the primary source."
            ),
            (
                f"Latest {job_payload.get('source_kind', 'job_link').replace('_', ' ')} analysis stored for {latest_analysis.job_title or 'the matched role'}."
                if latest_analysis
                else "No job-link analysis has been stored yet."
            ),
            "External evidence is pulled from verified macro, news, and job-opening sources with freshness metadata.",
        ],
        "processing": [
            f"Profile and resume skills are normalized into a comparable skill set of {len(resume_payload.get('skills', [])) or projection['projection_basis']['skills_count']} items.",
            "Job links are parsed for title, company, location, skill requirements, and experience expectations before fit scoring.",
            f"Projection mode is {projection.get('projection_mode', 'heuristic').replace('_', ' ')}. {projection.get('projection_method', '')}",
            (f"Career timing then blends market risk, financial runway, fixed monthly load, and job-fit into a readiness score of {career_timing['readiness_score']}/100."
             if career_timing["readiness_score"] is not None else "Career timing gives no readiness score until income, fresh market evidence and a scored job comparison all exist."),
        ],
        "verification": [
            "Resume files are stored with parser status and confidence instead of being silently trusted.",
            "Job pages are rejected if the parser cannot extract enough structure to analyze the role reliably.",
            "External records are cached with source URL, verified timestamp, and stale-after metadata.",
            "Career timing uses active bank balances and active loan obligations only, so inactive accounts or closed loans do not distort the runway.",
        ],
        "current_state": [
            f"Evidence records currently attached: {evidence_count}.",
            f"Latest career timing review date is {career_timing['next_review_date']}.",
            (
                f"Latest matched job contributes a rule-based fit score of {latest_fit}/100, not a hiring probability."
                if latest_fit is not None
                else "Job-fit influence is unavailable; review the saved resume and JD evidence."
            ),
        ],
    }


def _opening_filter_params(request) -> tuple[str, str]:
    return (
        str(request.query_params.get("country", "") or "").strip(),
        str(request.query_params.get("state", "") or "").strip(),
    )


def _career_dashboard_revision(user, *, country: str = "", state: str = "") -> str:
    profile = CareerProfile.objects.filter(user=user).first()
    resume_meta = CareerResume.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
    analysis_meta = CareerJobAnalysis.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_created=Max("created_at"), max_updated=Max("updated_at"))
    account_meta = BankAccount.objects.filter(user=user, is_active=True).aggregate(count=Count("id"), max_id=Max("id"), max_synced=Max("last_synced_at"))
    loan_meta = Loan.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"))
    return "|".join(
        str(value or "")
        for value in [
            getattr(profile, "role", ""),
            getattr(profile, "experience_years", 0),
            getattr(profile, "skills", ""),
            getattr(profile, "last_salary", 0),
            getattr(profile, "salary_currency", ""),
            resume_meta["count"], resume_meta["max_id"], resume_meta["max_updated"],
            analysis_meta["count"], analysis_meta["max_id"], analysis_meta["max_created"], analysis_meta["max_updated"],
            account_meta["count"], account_meta["max_id"], account_meta["max_synced"],
            loan_meta["count"], loan_meta["max_id"],
            country,
            state,
            "geography-v2",
        ]
    )


def _career_outcome_learning_payload(user) -> dict:
    analyses = CareerJobAnalysis.objects.filter(user=user).order_by("-updated_at", "-id")
    return job_intelligence.opportunity_outcome_learning_summary(analyses)


def _job_snapshot_payload(snapshot) -> dict:
    return {
        "closes_on": snapshot.closes_on,
        "title": snapshot.title,
        "company": snapshot.company,
        "location": snapshot.location,
        "required_skills": snapshot.required_skills,
        "experience_years": snapshot.experience_years,
        "salary_min": snapshot.salary_min,
        "salary_max": snapshot.salary_max,
        "salary_currency": snapshot.salary_currency,
        "salary_period": snapshot.salary_period,
        "employment_type": snapshot.employment_type,
        "source_kind": snapshot.source_kind,
    }


def _analysis_parser_state(snapshot, *, source_kind: str, attachment_present: bool = False) -> tuple[str, float]:
    confidence = 0.18
    if snapshot.title:
        confidence += 0.18
    if snapshot.company:
        confidence += 0.12
    if snapshot.location:
        confidence += 0.08
    if snapshot.required_skills:
        confidence += 0.16
    if snapshot.experience_years:
        confidence += 0.08
    if snapshot.salary_min or snapshot.salary_max:
        confidence += 0.1
    if snapshot.apply_url and snapshot.apply_url.startswith("http"):
        confidence += 0.08
    if source_kind == "job_page" and snapshot.description:
        confidence += 0.1
    if attachment_present:
        confidence += 0.06
    confidence = round(min(confidence, 0.96), 2)
    parser_status = "parsed" if confidence >= 0.62 else ("needs_review" if snapshot.description or snapshot.title or snapshot.company else "failed")
    return parser_status, confidence


class CareerProfileView(RetrieveUpdateAPIView):
    serializer_class = CareerProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return _get_profile(self.request.user)


class CareerResumeListView(ListAPIView):
    serializer_class = CareerResumeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return CareerResume.objects.filter(user=self.request.user).order_by("-created_at", "-id")


class CareerResumeUploadView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        resume_file = request.FILES.get("resume")
        if resume_file is None:
            return Response({"detail": "Upload a resume file first."}, status=status.HTTP_400_BAD_REQUEST)
        # The page's file picker offers only these types; the server enforces them (an .exe was stored as a CV, 2026-12-13).
        if os.path.splitext(resume_file.name)[1].lower() not in RESUME_FILE_EXTENSIONS:
            return Response({"detail": "This file type can't be a CV. Upload a PDF, Word, text, Markdown, RTF, HTML, ODT or image file."},
                            status=status.HTTP_400_BAD_REQUEST)

        parsed = resume_intelligence.parse(resume_file, resume_file.name, user=request.user)
        resume_file.seek(0)
        resume = CareerResume.objects.create(
            user=request.user,
            uploaded_file=resume_file,
            file_name=resume_file.name,
            parser_status=parsed.parser_status,
            parse_confidence=parsed.confidence,
            extracted_text=parsed.extracted_text,
            extracted_payload=parsed.payload,
            summary=parsed.summary,
            strengths="\n".join(parsed.strengths),
            weaknesses="\n".join(parsed.weaknesses),
        )
        record_parser_learning(
            user=request.user,
            scope="resume_document",
            filename=resume_file.name,
            detected_type="resume",
            text=parsed.extracted_text,
            field_names=[key for key, value in parsed.payload.items() if value not in ("", None, 0, [])],
            parser_status=parsed.parser_status,
            confidence=parsed.confidence,
        )
        resume_intelligence.record_parse_outcome(request.user, resume_file.name, parsed)
        profile = _get_profile(request.user)
        if parsed.parser_status == "parsed":
            # A weak or failed extraction is kept for review; it never fills the owner's profile on its own.
            resume_intelligence.apply_to_profile(profile, parsed)
        if parsed.parser_status != "parsed":
            operational_logging_service.log(
                user=request.user,
                module="career",
                category="document",
                scope="resume_document",
                event_type="resume_needs_review",
                severity="warning",
                document_id=resume.id,
                file_name=resume.file_name,
                message="Resume upload was saved, but Alfred still needs review before it can rely on the extracted career data.",
                payload={
                    "parser_status": parsed.parser_status,
                    "parse_confidence": parsed.confidence,
                    "summary": parsed.summary,
                },
            )
        raw_file_retention = purge_uploaded_file_after_extraction(
            resume,
            "uploaded_file",
            reason="resume_extraction_complete",
        )
        return Response(
            {
                "detail": (
                    "Resume uploaded and parsed."
                    if parsed.parser_status == "parsed"
                    else "Resume uploaded, but Alfred needs review because the text was weak, scanned, or in an unusual format. Your profile was not changed."
                ),
                "resume": CareerResumeSerializer(resume, context={"request": request}).data,
                "profile": CareerProfileSerializer(profile).data,
                "raw_file_retention": raw_file_retention,
            },
            status=status.HTTP_201_CREATED,
        )


class CareerResumeUseDetailsView(APIView):
    """The owner confirms a resume kept for review; its shown details then fill the profile like a clean parse."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        resume = get_object_or_404(CareerResume, pk=pk, user=request.user)
        payload = resume.extracted_payload if isinstance(resume.extracted_payload, dict) else {}
        if resume.parser_status == "parsed":
            return Response({"detail": "This resume was read cleanly; its details are already in use."}, status=status.HTTP_409_CONFLICT)
        if not any(payload.get(field) for field in ("role", "experience_years", "skills")):
            return Response({"detail": "Nothing usable was extracted. Enter your details in the profile instead."}, status=status.HTTP_400_BAD_REQUEST)
        profile = _get_profile(request.user)
        # Same rules as a clean parse: fill empty role/experience, merge skills; never overwrite owner-entered values.
        resume_intelligence.apply_to_profile(profile, ParsedResume(
            resume.parser_status, resume.parse_confidence, "", payload, "", [], []))
        if not payload.get("profile_confirmed_at"):
            resume.extracted_payload = {**payload, "profile_confirmed_at": timezone.now().isoformat()}
            resume.save(update_fields=["extracted_payload", "updated_at"])  # updated_at keys the dashboard cache
        return Response({"detail": "Your profile now uses these resume details.",
                         "resume": CareerResumeSerializer(resume, context={"request": request}).data,
                         "profile": CareerProfileSerializer(profile).data})


class CareerRecruiterMatchView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request):
        message_text = (request.data.get("message_text") or "").strip()
        attachment = request.FILES.get("attachment")
        mail_id = request.data.get("mail_id")
        if mail_id is not None:  # CAREER-04: an inbox email the person chose in reply watch, with its JD file if attached
            if message_text or attachment is not None:
                return Response({"detail": "Analyse either a chosen email or pasted text, not both."}, status=status.HTTP_400_BAD_REQUEST)
            from .services import career_mail
            try:
                mail = career_mail.read_message(request.user, mail_id)
            except career_mail.MailError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            message_text, attachment = mail["text"], mail["attachment"]
        if not message_text and attachment is None:
            return Response({"detail": "Paste recruiter mail text or upload a JD attachment first."}, status=status.HTTP_400_BAD_REQUEST)
        # The page's file picker list, enforced here: an .exe built a job match (2026-12-13).
        if attachment is not None and not attachment.name.lower().endswith((".pdf", ".doc", ".docx", ".txt", ".html", ".htm", ".rtf", ".odt")):
            return Response({"detail": "This file type can't be a job description. Upload a PDF, Word, text, HTML, RTF or ODT file."},
                            status=status.HTTP_400_BAD_REQUEST)

        latest_resume = _selected_resume(request)
        try:
            snapshot = job_intelligence.parse_recruiter_message(
                message_text,
                attachment=attachment,
                filename=getattr(attachment, "name", ""),
            )
        except APIException:
            raise
        except Exception as exc:
            return _career_error_response(exc, "Recruiter intake could not be parsed. Check the text or attachment and try again.")

        profile = _get_profile(request.user)
        resume_payload = latest_resume.extracted_payload if latest_resume else _resume_payload_from_profile(profile)
        macro = verified_intelligence.macro_context()
        income_signals = build_employment_income_signals(user=request.user, latest_resume=latest_resume, profile=profile)
        fit = job_intelligence.compare_resume_to_job(resume_payload, snapshot, resume_source={
            "kind": "resume_upload" if latest_resume else "manual_profile",
            "record_id": latest_resume.pk if latest_resume else profile.pk,
            "label": latest_resume.file_name if latest_resume else "Manual career profile",
            "parser_status": latest_resume.parser_status if latest_resume else "user_declared",
        })
        market = job_intelligence.market_outlook(snapshot.title or profile.role, snapshot.company, macro=macro)
        openings = job_intelligence.suggest_openings(snapshot.title or profile.role, resume_payload.get("skills") or [])
        compensation = job_intelligence.compensation_benchmark(
            role=snapshot.title or profile.role,
            location=snapshot.location or getattr(request.user, "city", ""),
            openings=openings["openings"],
            job_snapshot=snapshot,
            openings_evidence=openings["evidence"],
            current_income_annual=float(income_signals.get("annualized_compensation", 0) or 0),
        )
        parser_status, confidence = _analysis_parser_state(
            snapshot,
            source_kind=snapshot.source_kind,
            attachment_present=attachment is not None,
        )
        record_parser_learning(
            user=request.user,
            scope="recruiter_document",
            filename=getattr(attachment, "name", "") or "recruiter_message.txt",
            detected_type="recruiter_message" if message_text else "jd_attachment",
            text=snapshot.description,
            field_names=[
                field_name
                for field_name, value in {
                    "title": snapshot.title,
                    "company": snapshot.company,
                    "location": snapshot.location,
                    "salary_min": snapshot.salary_min,
                    "salary_max": snapshot.salary_max,
                    "employment_type": snapshot.employment_type,
                }.items()
                if value not in ("", None, 0)
            ] + list(snapshot.required_skills[:8]),
            parser_status=parser_status,
            confidence=confidence,
        )
        analysis = CareerJobAnalysis.objects.create(
            user=request.user,
            source_name=snapshot.source_name,
            source_document_name=getattr(attachment, "name", "") or "recruiter_message.txt",
            job_url=snapshot.job_url,
            apply_url=snapshot.apply_url,
            company=snapshot.company,
            job_title=snapshot.title,
            location=snapshot.location,
            parser_status=parser_status,
            parse_confidence=confidence,
            extracted_text=snapshot.description,
            fit_score=fit["fit_score"] if fit["fit_score"] is not None else 0,
            market_risk_score=market["risk_score"],
            strengths="\n".join(fit["strengths"]),
            gaps="\n".join(fit["gaps"]),
            summary=(f"Rule-based fit score {fit['fit_score']}/100; not a hiring probability." if fit["fit_score"] is not None else "Fit unavailable: review incomplete or ambiguous resume/JD evidence."),
            extracted_payload={
                "source_kind": snapshot.source_kind,
                "intake_confidence": confidence,
                "intake_message_text": message_text,
                "intake_combined_text": snapshot.description,
                "attachment_file_name": getattr(attachment, "name", ""),
                "resume_payload": resume_payload,
                "job_snapshot": _job_snapshot_payload(snapshot),
                "fit": fit,
                "compensation_benchmark": compensation,
                "intake_excerpt": snapshot.description[:2500],
            },
            evidence=[*market["evidence"], *(compensation.get("evidence") or [])][:8],
        )
        career_timing = _career_timing_payload(request.user, profile, market, analysis, latest_resume=latest_resume, income_signals=income_signals)
        study_recommendations = job_intelligence.build_study_recommendations(
            profile,
            resume_payload,
            latest_analysis=analysis,
            openings=openings["openings"],
        )
        return Response(
            {
                "analysis": CareerJobAnalysisSerializer(analysis).data,
                "job_snapshot": {
                    "source_name": snapshot.source_name,
                    "job_url": snapshot.job_url,
                    "apply_url": snapshot.apply_url,
                    "company": snapshot.company,
                    "title": snapshot.title,
                    "location": snapshot.location,
                    "required_skills": snapshot.required_skills,
                    "experience_years": snapshot.experience_years,
                    "salary_min": snapshot.salary_min,
                    "salary_max": snapshot.salary_max,
                    "salary_currency": snapshot.salary_currency,
                    "salary_period": snapshot.salary_period,
                    "employment_type": snapshot.employment_type,
                    "source_kind": snapshot.source_kind,
                },
                "fit": fit,
                "market": market,
                "career_timing": career_timing,
                "study_recommendations": study_recommendations,
                "openings": openings["openings"],
                "openings_evidence": openings["evidence"],
                "openings_source_coverage": openings.get("source_coverage", {}),
                "compensation_benchmark": compensation,
                "employment_signals": income_signals,
            }
        )


def _already_saved(user, job_url):
    """precheck-duplicate.mjs: say so before the same job is read and saved a second time."""
    job = application_book.saved_job(user, job_url)
    if job is None:
        return None
    return Response({"detail": f"You already saved this job on {timezone.localtime(job.created_at):%d %b %Y}: {job.job_title or 'Role'} at "
                               f"{job.company or 'an unnamed company'}. Open it to go on, or delete it first to read the page again.",
                     "code": "already_saved", "existing_id": job.pk}, status=status.HTTP_409_CONFLICT)


class CareerJobMatchView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request):
        job_url = (request.data.get("job_url") or "").strip()
        if not job_url:
            return Response({"detail": "Paste a job URL first."}, status=status.HTTP_400_BAD_REQUEST)
        already = _already_saved(request.user, job_url)
        if already:
            return already

        latest_resume = _selected_resume(request)
        profile = _get_profile(request.user)
        resume_payload = latest_resume.extracted_payload if latest_resume else _resume_payload_from_profile(profile)
        macro = verified_intelligence.macro_context()
        income_signals = build_employment_income_signals(user=request.user, latest_resume=latest_resume, profile=profile)

        try:
            job_snapshot = job_intelligence.parse_job_page(job_url)
        except Exception as exc:
            return _career_error_response(exc, {"robots_disallowed": ROBOTS_REFUSED_MESSAGE, "robots_unreadable": ROBOTS_UNREADABLE_MESSAGE}.get(
                getattr(exc, "code", ""), "Job page could not be parsed. Check the URL and try again."))
        already = _already_saved(request.user, job_snapshot.job_url)  # the page may have sent ALFRED on to its real address
        if already:
            return already

        fit = job_intelligence.compare_resume_to_job(resume_payload, job_snapshot, resume_source={
            "kind": "resume_upload" if latest_resume else "manual_profile",
            "record_id": latest_resume.pk if latest_resume else profile.pk,
            "label": latest_resume.file_name if latest_resume else "Manual career profile",
            "parser_status": latest_resume.parser_status if latest_resume else "user_declared",
        })
        market = job_intelligence.market_outlook(job_snapshot.title or profile.role, job_snapshot.company, macro=macro)
        openings = job_intelligence.suggest_openings(job_snapshot.title or profile.role, resume_payload.get("skills") or [])
        compensation = job_intelligence.compensation_benchmark(
            role=job_snapshot.title or profile.role,
            location=job_snapshot.location or getattr(request.user, "city", ""),
            openings=openings["openings"],
            job_snapshot=job_snapshot,
            openings_evidence=openings["evidence"],
            current_income_annual=float(income_signals.get("annualized_compensation", 0) or 0),
        )
        parser_status, parse_confidence = _analysis_parser_state(job_snapshot, source_kind=job_snapshot.source_kind)
        analysis = CareerJobAnalysis.objects.create(
            user=request.user,
            source_name=job_snapshot.source_name,
            source_document_name="job_page_url",
            job_url=job_snapshot.job_url,
            apply_url=job_snapshot.apply_url,
            company=job_snapshot.company,
            job_title=job_snapshot.title,
            location=job_snapshot.location,
            parser_status=parser_status,
            parse_confidence=parse_confidence,
            extracted_text=job_snapshot.description,
            fit_score=fit["fit_score"] if fit["fit_score"] is not None else 0,
            market_risk_score=market["risk_score"],
            strengths="\n".join(fit["strengths"]),
            gaps="\n".join(fit["gaps"]),
            summary=(f"Rule-based fit score {fit['fit_score']}/100; not a hiring probability." if fit["fit_score"] is not None else "Fit unavailable: review incomplete or ambiguous resume/JD evidence."),
            extracted_payload={
                "resume_payload": resume_payload,
                "job_snapshot": _job_snapshot_payload(job_snapshot),
                "fit": fit,
                "compensation_benchmark": compensation,
            },
            evidence=[*market["evidence"], *(compensation.get("evidence") or [])][:8],
        )
        career_timing = _career_timing_payload(request.user, profile, market, analysis, latest_resume=latest_resume, income_signals=income_signals)
        study_recommendations = job_intelligence.build_study_recommendations(
            profile,
            resume_payload,
            latest_analysis=analysis,
            openings=openings["openings"],
        )
        return Response(
            {
                "analysis": CareerJobAnalysisSerializer(analysis).data,
                "job_snapshot": {
                    "source_name": job_snapshot.source_name,
                    "job_url": job_snapshot.job_url,
                    "apply_url": job_snapshot.apply_url,
                    "company": job_snapshot.company,
                    "title": job_snapshot.title,
                    "location": job_snapshot.location,
                    "required_skills": job_snapshot.required_skills,
                    "experience_years": job_snapshot.experience_years,
                    "salary_min": job_snapshot.salary_min,
                    "salary_max": job_snapshot.salary_max,
                    "salary_currency": job_snapshot.salary_currency,
                    "salary_period": job_snapshot.salary_period,
                    "employment_type": job_snapshot.employment_type,
                    "source_kind": job_snapshot.source_kind,
                },
                "fit": fit,
                "market": market,
                "career_timing": career_timing,
                "study_recommendations": study_recommendations,
                "openings": openings["openings"],
                "openings_evidence": openings["evidence"],
                "openings_source_coverage": openings.get("source_coverage", {}),
                "compensation_benchmark": compensation,
                "employment_signals": income_signals,
            }
        )


class CareerOpportunityPagination(PageNumberPagination):
    page_size = 20


class CareerOpportunityListView(ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = CareerOpportunitySerializer
    pagination_class = CareerOpportunityPagination

    def get_queryset(self):
        return CareerJobAnalysis.objects.filter(user=self.request.user).order_by('-created_at','-id')


class CareerJobOutcomeView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        analysis = CareerJobAnalysis.objects.filter(user=request.user, id=pk).first()
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        if not isinstance(request.data,dict) or not isinstance(analysis.extracted_payload,dict):
            return Response({'detail':'Review a structured opportunity and outcome payload.'},status=status.HTTP_400_BAD_REQUEST)
        conflict={'detail':'This opportunity changed. Reload its saved outcome before editing again.'}
        if 'revision' in request.data and request.data['revision']!=CareerJobAnalysisSerializer(analysis).data['updated_at']:
            return Response(conflict,status=status.HTTP_409_CONFLICT)
        previous=analysis.extracted_payload.get('opportunity_outcome')
        payload=(previous if request.method=='PATCH' and isinstance(previous,dict) else {}) | request.data
        try:
            outcome = job_intelligence.normalize_opportunity_outcome(analysis, payload)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        extracted_payload = dict(analysis.extracted_payload or {})
        extracted_payload["opportunity_outcome"] = outcome
        # Compare-and-swap also protects SQLite, where select_for_update does not lock rows.
        updated=CareerJobAnalysis.objects.filter(pk=analysis.pk,user=request.user,
            updated_at=analysis.updated_at,extracted_payload=analysis.extracted_payload).update(
                extracted_payload=extracted_payload,updated_at=timezone.now())
        if not updated:
            return Response(conflict,status=status.HTTP_409_CONFLICT)
        analysis.refresh_from_db()
        return Response(
            {
                "analysis": CareerJobAnalysisSerializer(analysis).data,
                "opportunity": CareerOpportunitySerializer(analysis, context={"request": request}).data,
                "opportunity_outcome": outcome,
                "opportunity_outcome_learning": _career_outcome_learning_payload(request.user),
            }
        )

    patch = post


class CareerApplicationView(APIView):
    """Owner-set application stage or a follow-up the owner confirms was sent; ALFRED never sends anything."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        analysis = CareerJobAnalysis.objects.filter(user=request.user, id=pk).first()
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        if not isinstance(request.data, dict) or not isinstance(analysis.extracted_payload, dict):
            return Response({"detail": "Send a stage or a sent follow-up."}, status=status.HTTP_400_BAD_REQUEST)
        conflict = {"detail": "This opportunity changed. Reload it before editing again."}
        if "revision" in request.data and request.data["revision"] != CareerJobAnalysisSerializer(analysis).data["updated_at"]:
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        change = {key: value for key, value in request.data.items() if key != "revision"}
        try:
            application = application_tracker.apply_change(analysis.extracted_payload.get("application"), change,
                                                           today=timezone.localdate())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        extracted_payload = {**analysis.extracted_payload, "application": application}
        updated = CareerJobAnalysis.objects.filter(pk=analysis.pk, user=request.user, updated_at=analysis.updated_at,
            extracted_payload=analysis.extracted_payload).update(extracted_payload=extracted_payload, updated_at=timezone.now())
        if not updated:
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        analysis.refresh_from_db()
        return Response({"opportunity": CareerOpportunitySerializer(analysis, context={"request": request}).data})

    patch = post


class CareerMatchRecheckView(APIView):
    """Redo a stale job match from the saved posting with the owner's current resume; the old result is archived."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        analysis = CareerJobAnalysis.objects.filter(user=request.user, id=pk).first()
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        payload = analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}
        conflict = {"detail": "This opportunity changed. Reload it before editing again."}
        revision = request.data.get("revision") if isinstance(request.data, dict) else None
        if revision != CareerJobAnalysisSerializer(analysis).data["updated_at"]:
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        current = application_tracker.current_resume_evidence(request.user)
        freshness = application_tracker.match_freshness(payload, current)
        if freshness["status"] != "stale" or not freshness["can_recheck"]:
            detail = ("This match already uses your current resume." if freshness["status"] == "current"
                      else "This match cannot be re-checked: its posting or resume evidence was not saved. Run a new job match.")
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)
        latest = CareerResume.objects.filter(user=request.user).order_by("-created_at", "-id").first()
        profile = CareerProfile.objects.filter(user=request.user).first()
        resume_payload = latest.extracted_payload if latest else _resume_payload_from_profile(profile)
        saved = payload["job_snapshot"]
        try:
            job = JobPostingSnapshot(
                source_name=analysis.source_name, job_url=analysis.job_url, apply_url=analysis.apply_url,
                company=analysis.company, title=analysis.job_title, location=analysis.location,
                description=analysis.extracted_text or "",
                required_skills=[item for item in saved.get("required_skills") or [] if isinstance(item, str)],
                experience_years=float(saved.get("experience_years") or 0),
                employment_type=str(saved.get("employment_type") or ""), source_kind=str(saved.get("source_kind") or "job_page"))
        except (TypeError, ValueError):
            return Response({"detail": "The saved posting is unreadable. Run a new job match."}, status=status.HTTP_400_BAD_REQUEST)
        fit = job_intelligence.compare_resume_to_job(resume_payload, job, resume_source={
            "kind": current["kind"], "record_id": current["record_id"], "label": current["label"],
            "parser_status": latest.parser_status if latest else "user_declared",
        })
        updated = CareerJobAnalysis.objects.filter(pk=analysis.pk, user=request.user, updated_at=analysis.updated_at,
                                                   extracted_payload=analysis.extracted_payload).update(
            extracted_payload=application_tracker.rechecked_payload(payload, fit, resume_payload, today=timezone.localdate()),
            fit_score=fit["fit_score"] if fit["fit_score"] is not None else 0,
            strengths="\n".join(fit["strengths"]), gaps="\n".join(fit["gaps"]),
            summary=(f"Rule-based fit score {fit['fit_score']}/100; not a hiring probability." if fit["fit_score"] is not None
                     else "Fit unavailable: review incomplete or ambiguous resume/JD evidence."),
            updated_at=timezone.now())
        if not updated:
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        analysis.refresh_from_db()
        return Response({"opportunity": CareerOpportunitySerializer(analysis, context={"request": request}).data})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def career_follow_ups(request):
    """Follow-ups due or coming up across the owner's saved opportunities, earliest first."""
    today = timezone.localdate()
    rows = []
    unavailable = []
    for analysis in CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id")[:300]:
        payload = analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}
        follow_up = application_tracker.follow_up_status(payload.get("application"), today=today)
        if follow_up["status"] in {"due", "upcoming"}:
            rows.append({"id": analysis.pk, "job_title": analysis.job_title, "company": analysis.company,
                         "stage": payload["application"]["stage"], **follow_up})
        elif follow_up['status'] == 'unavailable':
            unavailable.append({'id':analysis.pk, 'job_title':analysis.job_title, 'company':analysis.company,
                                'detail':follow_up['detail']})
    rows.sort(key=lambda row: (row["due_on"], row["id"]))
    response = Response({"today": today.isoformat(), "due": [row for row in rows if row["status"] == "due"],
                     "upcoming": [row for row in rows if row["status"] == "upcoming"][:20],
                     'unavailable':unavailable[:20], 'unavailable_count':len(unavailable)})
    response['Cache-Control'] = 'no-store, private'
    return response


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def career_tracker(request):
    """Every application of the owner, one light line each, newest change first; opening one reads the rest."""
    today = timezone.localdate()
    saved = CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id").values(
        "id", "company", "job_title", "location", "extracted_payload__application", "extracted_payload__sent_messages")
    rows = [{**{key: row[key] for key in ("id", "company", "job_title", "location")},
             **application_tracker.tracker_row(row["extracted_payload__application"], row["extracted_payload__sent_messages"], today=today)}
            for row in saved]
    # Only a job not applied for yet has a closing date worth showing, so only those postings are read.
    waiting = [row["id"] for row in rows if row["group"] == "ready"]
    closes = {job.pk: posting_checks.closes(job, today=today) for job in
              CareerJobAnalysis.objects.filter(user=request.user, pk__in=waiting[:300]).only("extracted_text", "extracted_payload")}
    response = Response({"applications": [{**row, "closes": closes.get(row["id"])} for row in rows]})
    response["Cache-Control"] = "no-store, private"
    return response


class CareerResumeCompareView(APIView):
    """What changed between two of the owner's resumes: skills, role and experience."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        resumes = CareerResume.objects.filter(user=request.user)
        try:
            ids = [serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(request.query_params.get(key))
                   for key in ("from", "to")]
        except serializers.ValidationError:
            return Response({"detail": "Choose two saved resumes to compare."}, status=status.HTTP_400_BAD_REQUEST)
        older, newer = (get_object_or_404(resumes, pk=item) for item in ids)
        describe = lambda item: {"id": item.pk, "file_name": item.file_name, "uploaded_at": item.created_at,
                                 "parser_status": item.parser_status}
        return Response({"from": describe(older), "to": describe(newer),
                         **application_tracker.compare_resumes(older.extracted_payload or {}, newer.extracted_payload or {})})


class CareerProjectionSimulationView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request):
        serializer = CareerProjectionScenarioSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile = _get_profile(request.user)
        latest_resume = CareerResume.objects.filter(user=request.user).order_by("-created_at", "-id").first()
        macro = verified_intelligence.macro_context()

        return Response(
            build_projection_simulation(
                user=request.user,
                profile=profile,
                macro=macro,
                latest_resume=latest_resume,
                overrides=serializer.validated_data,
            )
        )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def career_projection(request):
    """Get career growth projection."""
    try:
        profile = _get_profile(request.user)
        latest_resume = CareerResume.objects.filter(user=request.user).order_by("-created_at", "-id").first()
        macro = verified_intelligence.macro_context()
        income_signals = build_employment_income_signals(user=request.user, latest_resume=latest_resume, profile=profile)
        projection = _career_projection_payload(request.user, profile, macro=macro, latest_resume=latest_resume, income_signals=income_signals)
        latest_analysis = CareerJobAnalysis.objects.filter(user=request.user).exclude(source_document_name=application_book.OWN_ENTRY).order_by("-created_at", "-id").first()
        role = profile.role if profile.role and profile.role != "Profile pending" else ""
        market = job_intelligence.market_outlook(role, macro=macro) if role else job_intelligence.market_without_role(macro)
        return Response(
            {
                **projection,
                "career_timing": _career_timing_payload(request.user, profile, market, latest_analysis, latest_resume=latest_resume, income_signals=income_signals),
                "employment_signals": income_signals,
            }
        )
    except Exception as exc:
        return _career_error_response(
            exc, "Career projection is temporarily unavailable. Please try again.",
            field="error", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def career_dashboard(request):
    _get_profile(request.user)
    country, state = _opening_filter_params(request)
    payload = materialize_payload(
        namespace="career-dashboard",
        user_id=request.user.id,
        revision=_career_dashboard_revision(request.user, country=country, state=state) + ":discovery-v2",
        ttl_seconds=45,
        builder=lambda: _career_dashboard_payload(request),
    )
    # Owner caching cannot extend a job feed's evidence lifetime.
    payload["openings"] = [{**item, "source_status": (source_status := job_intelligence.opening_evidence_status(item.get("source_evidence") or {})),
        "verified_source": source_status == "fresh"} for item in payload.get("openings", [])]
    payload["openings_evidence"] = job_intelligence.current_openings_evidence(payload.get("openings_evidence") or {})
    payload["experience_check"] = _experience_check(request.user)  # outside the cache: it moves with today's date
    return Response(payload)


def _experience_check(user) -> dict | None:
    """Years worked from the latest CV's job dates, and a warning when the CV's own "N years" claim or the profile disagrees."""
    resume = CareerResume.objects.filter(user=user).order_by("-created_at", "-id").only("extracted_text").first()
    today = timezone.localdate()
    found = experience_from_cv(resume.extracted_text if resume else "", today)
    if not found:
        return None
    years, stated = found["years"], found["stated_years"]
    warnings = []
    # "5+ years" still fits 5.9 years worked; it is stale from 6, and overstated below 5.
    if stated is not None and (years < stated or int(years) > int(stated)):
        warnings.append(f"Your CV says {stated:g}+ years of experience, but its job dates add up to {years:.1f} years "
                        f"as of {today:%B %Y}. Update the CV.")
    profile = CareerProfile.objects.filter(user=user).values_list("experience_years", flat=True).first()
    suggest = profile is not None and abs(profile - years) >= 0.5
    if suggest:
        warnings.append(f"Your profile says {profile:g} years; job matching uses that figure until you change it.")
    return {"years": years, "months": found["months"], "stated_years": stated, "as_of": today.isoformat(), "warnings": warnings,
            "suggested_profile_years": years if suggest else None,  # the owner applies it with a button; never saved here
            "periods": found["periods"]}


def _career_dashboard_payload(request) -> dict:
    profile = _get_profile(request.user)
    latest_resume = CareerResume.objects.filter(user=request.user).order_by("-created_at", "-id").first()
    latest_analysis = CareerJobAnalysis.objects.filter(user=request.user).exclude(source_document_name=application_book.OWN_ENTRY).order_by("-created_at", "-id").first()
    macro = verified_intelligence.macro_context()
    income_signals = build_employment_income_signals(user=request.user, latest_resume=latest_resume, profile=profile)
    country, state = _opening_filter_params(request)
    projection = _career_projection_payload(request.user, profile, macro=macro, latest_resume=latest_resume, income_signals=income_signals)
    role = profile.role if profile.role and profile.role != "Profile pending" else (latest_resume.extracted_payload.get("role", "") if latest_resume else "")
    # Uploads merge resume skills into the profile, so the owner's saved list is the configured search.
    skills = _resume_payload_from_profile(profile)["skills"] or (latest_resume.extracted_payload.get("skills", []) if latest_resume else [])
    market = job_intelligence.market_outlook(role, macro=macro) if role else job_intelligence.market_without_role(macro)
    openings = job_intelligence.suggest_openings(role, skills, country=country, state=state)  # with no role, your skills alone
    career_timing = _career_timing_payload(request.user, profile, market, latest_analysis, latest_resume=latest_resume, income_signals=income_signals)
    study_recommendations = _study_recommendations_payload(profile, latest_resume, latest_analysis, openings["openings"])
    data_pipeline = _career_data_pipeline_payload(profile, latest_resume, latest_analysis, projection, market, career_timing)
    compensation_benchmark = _compensation_benchmark_payload(
        request.user,
        profile,
        openings=openings["openings"],
        openings_evidence=openings["evidence"],
        latest_analysis=latest_analysis,
        latest_resume=latest_resume,
        income_signals=income_signals,
        country=country,
        state=state,
    )
    return {
        "profile": CareerProfileSerializer(profile).data,
        "employment_signals": income_signals,
        "projection": projection,
        "latest_resume": CareerResumeSerializer(latest_resume, context={"request": request}).data if latest_resume else None,
        "latest_job_analysis": CareerJobAnalysisSerializer(latest_analysis).data if latest_analysis else None,
        "market": market,
        "career_timing": career_timing,
        "study_recommendations": study_recommendations,
        "data_pipeline": data_pipeline,
        "openings": openings["openings"],
        "openings_evidence": openings["evidence"],
        "openings_source_coverage": openings.get("source_coverage", {}),
        "opening_filters": openings.get("filters", {}),
        "active_opening_filters": openings.get("active_filters", {"country": country, "state": state}),
        "opening_counts": {
            "total_candidates": openings.get("total_candidates", len(openings["openings"])),
            "filtered_candidates": openings.get("filtered_candidates", len(openings["openings"])),
        },
        "compensation_benchmark": compensation_benchmark,
        "opportunity_outcome_learning": _career_outcome_learning_payload(request.user),
    }


def _owned_analysis(request, pk):
    return CareerJobAnalysis.objects.filter(user=request.user, id=pk).first()


class CareerApplicationBookView(APIView):
    """The owner's own records: add one by hand, import another tracker's CSV after a preview, or download them all."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser]

    def get(self, request):
        from django.http import HttpResponse
        rows = CareerJobAnalysis.objects.filter(user=request.user).order_by("-created_at", "-id")
        response = HttpResponse(application_book.to_csv(rows.iterator(chunk_size=200)), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="applications.csv"'
        response["Cache-Control"] = "no-store, private"
        return response

    def post(self, request):
        from alfred_ai.services.upload_limits import read_upload_bytes
        if not isinstance(request.data, dict):
            return Response({"detail": "Send one application or a file."}, status=status.HTTP_400_BAD_REQUEST)
        today, latest, profile = timezone.localdate(), _draft_sources(request.user)[0], _get_profile(request.user)
        resume = {"resume_payload": latest.extracted_payload if latest else _resume_payload_from_profile(profile), "resume_source": {
            "kind": "resume_upload" if latest else "manual_profile", "record_id": latest.pk if latest else profile.pk,
            "label": latest.file_name if latest else "Manual career profile", "parser_status": latest.parser_status if latest else "user_declared"}}
        upload = request.FILES.get("file")
        try:
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=request.user.pk)  # a double click must not add everything twice
                if upload is None:
                    analysis = application_book.add(request.user, request.data, today=today, **resume)
                    return Response({"opportunity": CareerOpportunitySerializer(analysis, context={"request": request}).data}, status=status.HTTP_201_CREATED)
                order = {"day": True, "month": False}.get(request.data.get("dates"))
                planned = application_book.plan(read_upload_bytes(upload).decode("utf-8-sig", "replace"), request.user, today=today, day_first=order)
                added = application_book.import_rows(request.user, planned, today=today, **resume) if request.data.get("confirm") == "true" else None
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({**planned, "added": added})


class CareerJobAnalysisDetailView(APIView):
    """Open, correct or delete one saved job; its match, notes, outcome and application history live on the record and go with it."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def patch(self, request, pk):
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        if not isinstance(request.data, dict) or not isinstance(analysis.extracted_payload, dict):
            return Response({"detail": "Send something to change."}, status=status.HTTP_400_BAD_REQUEST)
        conflict = {"detail": "This opportunity changed. Reload it before editing again."}
        if request.data.get("revision") != CareerJobAnalysisSerializer(analysis).data["updated_at"]:
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        try:
            changes = application_book.edit(analysis, request.data)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if not CareerJobAnalysis.objects.filter(pk=analysis.pk, user=request.user, updated_at=analysis.updated_at,
                                                extracted_payload=analysis.extracted_payload).update(**changes, updated_at=timezone.now()):
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        analysis.refresh_from_db()
        return Response({"opportunity": CareerOpportunitySerializer(analysis, context={"request": request}).data})

    def get(self, request, pk):
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(CareerOpportunitySerializer(analysis, context={"request": request}).data)

    def delete(self, request, pk):
        deleted, _ = CareerJobAnalysis.objects.filter(user=request.user, id=pk).delete()
        if not deleted:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _draft_sources(user):
    return (CareerResume.objects.filter(user=user).order_by("-created_at", "-id").first(),
            CareerProfile.objects.filter(user=user).first())


class CareerTriageView(APIView):
    """Career Ops triage on the owner's brief; saves only the score on this opportunity."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        if not isinstance(analysis.extracted_payload, dict):
            return Response({"detail": "This opportunity has no saved job match."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            brief = application_kit.clean_brief(request.data.get("brief") if isinstance(request.data, dict) else None)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        profile = CareerProfile.objects.filter(user=request.user).first()
        result = application_kit.triage(analysis, brief, profile_role=getattr(profile, "role", ""), today=timezone.localdate())
        updated = CareerJobAnalysis.objects.filter(pk=analysis.pk, user=request.user, updated_at=analysis.updated_at,
            extracted_payload=analysis.extracted_payload).update(extracted_payload={**analysis.extracted_payload, "triage": result},
                                                                 updated_at=timezone.now())
        if not updated:
            return Response({"detail": "This opportunity changed. Reload it before scoring again."}, status=status.HTTP_409_CONFLICT)
        analysis.refresh_from_db()
        return Response({"opportunity": CareerOpportunitySerializer(analysis, context={"request": request}).data})


class CareerBatchTriageView(APIView):
    """Career Ops batch: triage every saved opportunity on one brief, best first. Saves only each triage result."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request):
        try:
            brief = application_kit.clean_brief(request.data.get("brief") if isinstance(request.data, dict) else None)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        profile = CareerProfile.objects.filter(user=request.user).first()
        today, results, skipped = timezone.localdate(), [], 0
        for analysis in CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id")[:300]:
            if not isinstance(analysis.extracted_payload, dict) or not analysis.extracted_payload:
                skipped += 1
                continue
            result = application_kit.triage(analysis, brief, profile_role=getattr(profile, "role", ""), today=today)
            saved = CareerJobAnalysis.objects.filter(pk=analysis.pk, user=request.user, updated_at=analysis.updated_at).update(
                extracted_payload={**analysis.extracted_payload, "triage": result}, updated_at=timezone.now())
            results.append({"id": analysis.pk, "title": analysis.job_title, "company": analysis.company, "score": result["score"],
                            "verdict": result["verdict"], "reason": result["reason"], "saved": bool(saved)})
        results.sort(key=lambda row: (row["score"] is None, -(row["score"] or 0)))
        return Response({"results": results, "skipped": skipped,
                         "basis": "Same triage formula as a single opportunity. A filter for your time, not a hiring prediction."})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def career_triage_brief(request):
    """The brief retro saved, else the one used for the owner's most recent triage, so the form starts from it."""
    from .services import career_tools
    analyses = CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id")[:300]
    return Response({"brief": career_tools.saved_brief(request.user, analyses)})


class CareerApplicationKitView(APIView):
    """Read-only CV, cover letter or email drafts from the owner's CV and this saved match. Nothing is sent or stored."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        resume, profile = _draft_sources(request.user)
        kind = request.query_params.get("type", "")
        if kind == "cv":
            return Response(application_kit.tailored_cv(analysis, resume, profile))
        if kind == "evaluation":
            others = CareerJobAnalysis.objects.filter(user=request.user, company__iexact=analysis.company).exclude(pk=analysis.pk) \
                if analysis.company else CareerJobAnalysis.objects.none()
            return Response(evaluation.evaluation_report(analysis, resume, profile, today=timezone.localdate(),
                                                         others=list(others.order_by("-id")[:100])))
        if kind == "cover":
            return Response(application_kit.cover_letter(analysis, resume, profile, today=timezone.localdate()))
        if kind == "email":
            triage = analysis.extracted_payload.get("triage") if isinstance(analysis.extracted_payload, dict) else None
            try:
                return Response(application_kit.email_draft(analysis, resume, profile, kind=request.query_params.get("kind", ""),
                                                            triage_score=(triage or {}).get("score")))
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        from .services import application_extras, career_tools
        if kind == "ats":
            return Response(application_extras.ats_check(analysis, resume, profile))
        if kind == "linkedin":
            try:
                return Response(application_extras.linkedin_note(analysis, resume, profile, kind=request.query_params.get("kind", ""),
                                                                 name=request.query_params.get("name", ""),
                                                                 premium=request.query_params.get("premium") == "1"))
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if kind == "negotiation":
            analyses = CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id")[:300]
            return Response(application_extras.negotiation_points(analysis, resume, profile, career_tools.saved_brief(request.user, analyses)))
        return Response({"detail": "Choose cv, cover, email, evaluation, ats, linkedin or negotiation."}, status=status.HTTP_400_BAD_REQUEST)


class CareerBulletRewriteView(APIView):
    """Suggest clearer wording for the CV bullets that fit this job, through local Ollama only. Nothing is stored."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from .services import bullet_rewrite
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        resume, _ = _draft_sources(request.user)
        if resume is None or not (resume.extracted_text or "").strip():
            return Response({"detail": "Upload your CV first; bullets are taken from it."}, status=status.HTTP_400_BAD_REQUEST)
        facts = application_kit._facts(analysis, resume.extracted_payload if isinstance(resume.extracted_payload, dict) else {})
        bullets = application_kit.ranked_achievements(resume.extracted_text, facts["terms"], 5)
        if not bullets:
            return Response({"detail": "No achievement bullets were found in your CV."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            results = bullet_rewrite.rewrite_bullets(bullets, facts["terms"])
        except EmbeddingUnavailable:
            return Response({"detail": "Local AI is not available. Start Ollama on this computer and try again."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"results": results, "basis": "Suggested by your local model. ALFRED rejects any suggestion that adds or drops a "
                         "number, name, tool, job keyword or bigger scope. Nothing was saved; copy what you want."})


class CareerFormAnswersView(APIView):
    """Draft answers to an application form's questions through local Ollama only (Career Ops block H). Nothing is stored or sent."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from .services import bullet_rewrite
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        triage = analysis.extracted_payload.get("triage") if isinstance(analysis.extracted_payload, dict) else None
        score = (triage or {}).get("score") if isinstance(triage, dict) else None
        if not isinstance(score, (int, float)) or score < bullet_rewrite.FORM_SCORE:
            return Response({"available": False, "reason": "Form answers are drafted only for a job that scores 4.5 or more in triage"
                             + (f"; this one scored {score}." if isinstance(score, (int, float)) else ". Score this opportunity first.")})
        resume, _ = _draft_sources(request.user)
        cv_text = (resume.extracted_text or "").strip() if resume else ""
        if not cv_text:
            return Response({"detail": "Upload your CV first; answers are drawn from it."}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        facts = application_kit._facts(analysis, resume.extracted_payload if isinstance(resume.extracted_payload, dict) else {})
        jd = " ".join(str(analysis.extracted_text or "").split())[:6000]
        try:
            questions = bullet_rewrite.form_questions(data.get("questions"), facts["company"], analysis.extracted_text)
            results = bullet_rewrite.form_answers(questions, {
                "job": {"title": facts["title"], "company": facts["company"], "location": facts["location"], "description": jd},
                "candidate": {"current_role": facts["role"], "skills": facts["skills"][:30], "skills_this_job_asks_for": facts["matched"][:15],
                              "results_from_cv": application_kit.ranked_achievements(cv_text, facts["terms"], 8)}},
                f"{cv_text}\n{jd}\n{facts['title']} {facts['company']} {facts['location']}")
        except EmbeddingUnavailable:
            return Response({"detail": "Local AI is not available. Start Ollama on this computer and try again."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        response = Response({"available": True, "score": score, "results": results,
                             "basis": "Drafted by your local model from your CV and this job. An answer with a number, name, tool or "
                                      "scope your CV and the job do not state is withheld. Nothing was saved or sent; check every "
                                      "word, then copy what is true into the form yourself."})
        response["Cache-Control"] = "no-store, private"
        return response


class CareerPracticeFeedbackView(APIView):
    """Comments on one typed practice answer from the local model only. Nothing is stored or sent elsewhere."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from .services import bullet_rewrite, interview_notes
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if isinstance(request.data, dict) else {}
        round_type = data.get("round_type") if data.get("round_type") in interview_notes.ROUND_TYPES else "other"
        resume, _ = _draft_sources(request.user)
        try:
            turn = interview_notes._turn({"question": data.get("question"), "answer": data.get("answer")})
            result = bullet_rewrite.practice_feedback(turn["question"], turn["answer"], round_type, resume.extracted_text if resume else "")
        except EmbeddingUnavailable:
            return Response({"detail": "Local AI is not available. Start Ollama on this computer and try again."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        response = Response({**result, "basis": "From your local model, which may be wrong. Comments that bring in figures not in "
                             "your answer or CV are withheld. Nothing was saved."})
        response["Cache-Control"] = "no-store, private"
        return response


class CareerSendEmailView(APIView):
    """CAREER2-002: review an email (attachment manifest and checklist), then send exactly that after the owner confirms."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk, action):
        from .services import application_send
        analysis = _owned_analysis(request, pk) if action in ("review", "send") else None
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if isinstance(request.data, dict) else {}
        resume, _ = _draft_sources(request.user)
        fields = {"to": data.get("to"), "subject": data.get("subject"), "body": data.get("body"), "attach_cv": data.get("attach_cv") is True}
        try:
            if action == "review":
                return Response(application_send.review(request.user, analysis, resume, **fields))
            if data.get("confirm") is not True:
                return Response({"detail": "Confirm that you want to send this email."}, status=status.HTTP_400_BAD_REQUEST)
            record, created = application_send.send(request.user, analysis, resume, confirmation=data.get("confirmation"),
                                                    resend_unconfirmed=data.get("resend_unconfirmed") is True, **fields)
        except application_send.SendRefused as exc:
            return Response({"detail": str(exc)}, status=exc.status)
        return Response({"sent": record, "already_sent": not created}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class CareerOfferPrepView(APIView):
    """Clause walk and pay comparison for pasted offer text; the text is not stored or sent anywhere."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if isinstance(request.data, dict) else {}
        offered = data.get("offered") if isinstance(data.get("offered"), dict) and data["offered"].get("amount") not in (None, "") else None
        try:
            return Response(application_kit.offer_prep(analysis, offer_text=data.get("offer_text") if isinstance(data.get("offer_text"), str) else "",
                                                       offered=offered, profile=CareerProfile.objects.filter(user=request.user).first()))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class CareerAllInPayView(APIView):
    """All-in yearly pay for an offer and the current job, on one basis (career-ops all-in-comp.mjs). Nothing is stored."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from .services import application_extras
        if _owned_analysis(request, pk) is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            return Response(application_extras.all_in_pay(data.get("offer"), data.get("current"), data.get("currency")))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class CareerPrepPlanView(APIView):
    """A time-blocked interview prep plan and its calendar file, from a chosen time or a pasted .ics invite. Nothing is stored."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from datetime import datetime
        from .services import application_extras
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if isinstance(request.data, dict) else {}
        zone, now = timezone.get_current_timezone(), timezone.localtime()
        try:
            invite = application_extras.read_invite(data["ics"], zone) if isinstance(data.get("ics"), str) and data["ics"].strip() else None
            if invite:
                when = datetime.fromisoformat(invite["start"]).astimezone(zone)
            else:
                try:
                    when = datetime.fromisoformat(str(data.get("interview_at") or "")).replace(tzinfo=zone)
                except ValueError:
                    raise ValueError("Choose the interview's date and time, or paste the invite.") from None
            plan = application_extras.prep_plan(when, now)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        response = Response({**plan, "invite": invite, "ics": application_extras.plan_ics(plan, analysis.job_title or "Interview", analysis.company, now),
                             "basis": "Prep plan: one study block a day at 19:00, logistics the evening before and a warm-up an hour "
                                      "before. Download the calendar file to add every block at once; ALFRED does not change your calendar."})
        response["Cache-Control"] = "no-store, private"
        return response


class CareerStillOpenView(APIView):
    """Read a saved posting's page once to see if it is still open (career-ops liveness). Nothing is stored."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from .services import job_sources
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(job_sources.still_open(analysis.job_url, analysis.extracted_text))


class CareerInterviewNotesView(APIView):
    """The owner's interview notes on one saved job: stories, debriefs, research, transcripts and practice rounds."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def get(self, request, pk):
        """The research checklist to copy, and with ?round= the questions for one practice round. Nothing is stored."""
        from .services import interview_notes
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        data = {"research_prompt": interview_notes.research_prompt(analysis)}
        if request.query_params.get("round"):
            try:
                data["practice"] = interview_notes.practice_questions(analysis, request.query_params["round"])
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        response = Response(data)
        response["Cache-Control"] = "no-store, private"
        return response

    def post(self, request, pk):
        from .services import interview_notes
        analysis = _owned_analysis(request, pk)
        if analysis is None:
            return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
        if not isinstance(request.data, dict) or not isinstance(analysis.extracted_payload, dict):
            return Response({"detail": "Send one interview notes change."}, status=status.HTTP_400_BAD_REQUEST)
        conflict = {"detail": "This opportunity changed. Reload it before editing again."}
        if "revision" in request.data and request.data["revision"] != CareerJobAnalysisSerializer(analysis).data["updated_at"]:
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        try:
            notes = interview_notes.apply_change(analysis.extracted_payload.get("interview_notes"), request.data,
                                                 today=timezone.localdate())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        updated = CareerJobAnalysis.objects.filter(pk=analysis.pk, user=request.user, updated_at=analysis.updated_at,
            extracted_payload=analysis.extracted_payload).update(
                extracted_payload={**analysis.extracted_payload, "interview_notes": notes}, updated_at=timezone.now())
        if not updated:
            return Response(conflict, status=status.HTTP_409_CONFLICT)
        analysis.refresh_from_db()
        return Response({"opportunity": CareerOpportunitySerializer(analysis, context={"request": request}).data})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def career_story_bank(request):
    """The owner's stories across saved jobs; figures the current CV does not contain are listed per story."""
    from .services import interview_notes
    resume, _ = _draft_sources(request.user)
    analyses = CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id")[:300]
    bank = interview_notes.story_bank(analyses, resume.extracted_text if resume else "")
    question = request.query_params.get("question", "")
    if question:
        try:
            return Response({"matches": interview_notes.story_match(question, bank)}, headers={"Cache-Control": "no-store, private"})
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    response = Response({"stories": bank, "digest": interview_notes.weekly_digest(analyses, today=timezone.localdate()),
                         "basis": "Your own stories. A number your current CV does not contain is listed as not in your CV: "
                                  "say it only if you can stand behind it."})
    response["Cache-Control"] = "no-store, private"
    return response


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def career_patterns(request):
    from .services import interview_notes
    analyses = list(CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id")[:300])
    resume, profile = _draft_sources(request.user)
    cv_text = resume.extracted_text if resume else ""
    brief = next((analysis.extracted_payload["triage"]["brief"] for analysis in analyses if isinstance(analysis.extracted_payload, dict)
                  and isinstance(analysis.extracted_payload.get("triage"), dict) and isinstance(analysis.extracted_payload["triage"].get("brief"), dict)), {})
    role = getattr(profile, "role", "") or ""
    targets = brief.get("target_roles") or ([role] if role and role.casefold() != "profile pending" else [])
    response = Response({**application_kit.patterns(analyses), "calibration": application_kit.calibration(analyses),
                         "pace": application_tracker.pace(analyses, today=timezone.localdate()),
                         "skill_gaps": application_kit.skill_gaps(analyses, cv_text),
                         "titles": application_kit.title_suggestions(analyses, targets, cv_text),
                         "red_flags": interview_notes.red_flags(analyses, request.query_params.get("jurisdiction", ""))})
    response["Cache-Control"] = "no-store, private"
    return response


class CareerPlanCheckView(APIView):
    """Score a course (training.md) or portfolio project (project.md) against your saved jobs and gaps. Nothing is stored."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, kind):
        analyses = list(CareerJobAnalysis.objects.filter(user=request.user).order_by("-updated_at", "-id")[:300])
        resume, _ = _draft_sources(request.user)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            result = application_kit.plan_check(kind, data, analyses, resume.extracted_text if resume else "")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        response = Response(result)
        response["Cache-Control"] = "no-store, private"
        return response


def career_tailored_cv_print(request, pk):
    """Printable single-column CV page; the browser's Save as PDF keeps its text selectable."""
    from django.contrib.auth.views import redirect_to_login
    from django.http import Http404
    from django.shortcuts import render
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    analysis = _owned_analysis(request, pk)
    if analysis is None:
        raise Http404
    resume, profile = _draft_sources(request.user)
    cv = application_kit.tailored_cv(analysis, resume, profile)
    if request.GET.get("format") == "tex" and cv.get("available"):
        from django.http import HttpResponse
        response = HttpResponse(application_kit.cv_latex(cv["text"]), content_type="application/x-tex; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="tailored-cv-{analysis.pk}.tex"'
        response["Cache-Control"] = "no-store"
        return response
    styled = request.GET.get("style") == "styled"
    return render(request, "career/tailored_cv_print.html", {"cv": cv, "analysis": analysis, "styled": styled,
                                                             "blocks": application_kit.cv_blocks(cv.get("text", "")) if styled else []})


class CareerToolsView(APIView):
    """More Career Ops modes: master profile, GitHub expand, company discover, gambit and retro (owner approval 2026-11-18)."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser]  # multipart only carries LinkedIn's Connections.csv

    def _state(self, user, resume):
        from .services import career_tools, employer_registry
        from .services import h1b_sponsor, job_watch, reply_watch
        return {"profile": career_tools.master_profile(user, resume), "companies": career_tools.watched(user),
                "registry": {"boards": len(employer_registry.boards()), "credit": employer_registry.CREDIT,
                             "credit_url": employer_registry.CREDIT_URL},
                "github": career_tools.github_username(resume), "replies_ready": reply_watch.configured(user),
                "sponsor": h1b_sponsor.status(), "daily": job_watch.status(user, timezone.localdate())}

    def get(self, request):
        resume, _ = _draft_sources(request.user)
        response = Response(self._state(request.user, resume))
        response["Cache-Control"] = "no-store, private"
        return response

    def post(self, request):
        # ALFRED answers with four web threads: a slow job site may not hold one for minutes (audit 2026-12-22, R4).
        from time import monotonic
        from alfred_ai.services.public_http import total_deadline
        token = total_deadline.set(monotonic() + 45)
        try:
            return self._run(request)
        finally:
            total_deadline.reset(token)

    def _run(self, request):
        from alfred_ai.services.upload_limits import read_upload_bytes
        from .services import career_leads, career_tools
        user, data = request.user, request.data if isinstance(request.data, dict) else {}
        resume, profile = _draft_sources(user)
        analyses = CareerJobAnalysis.objects.filter(user=user).order_by("-updated_at", "-id")[:300]
        operation = data.get("operation")
        try:
            if operation == "profile_save":
                extra = career_tools.github_suggestions(data["username"], resume) if data.get("username") else []
                result = career_tools.save_profile(user, resume, data.get("keep") or [], data.get("drop") or [], extra=extra)
            elif operation == "github":
                result = {"suggestions": career_tools.github_suggestions(data.get("username"), resume)}
            elif operation == "companies_add":
                result = career_tools.add_companies(user, data.get("names"))
            elif operation == "companies_search":
                result = career_tools.search_companies(data.get("query"))
            elif operation == "company_remove":
                result = career_tools.remove_company(user, data.get("name"))
            elif operation == "open_roles":
                result = career_tools.open_roles(user, career_tools.targets(user), remote=data.get("remote") is True,
                                                 days=7 if data.get("recent") is True else 0)
            elif operation == "job_sites":
                from .services import job_scanners
                result = job_scanners.search(career_tools.targets(user), data.get("query") if isinstance(data.get("query"), str) else "",
                                             remote_only=data.get("remote") is True, days=7 if data.get("recent") is True else 0,
                                             area=data.get("area") or "world")
            elif operation == "daily_search":
                from .services import job_watch
                result = job_watch.set_search(user, data)
            elif operation == "gambit":
                result = career_tools.gambit(resume, company=data.get("company"), notes=data.get("notes"), role=data.get("role"))
            elif operation == "retro":
                result = career_tools.retro(user, data.get("corrections"), analyses=analyses)
            elif operation == "replies":
                from .services import reply_watch
                result = reply_watch.check(user)
            elif operation in {"sponsor_import", "sponsor_check"}:
                from .services import h1b_sponsor
                result = h1b_sponsor.build_index() if operation == "sponsor_import" else h1b_sponsor.check(data.get("company"))
            elif operation == "linkedin_alert":
                result = career_leads.linkedin_alert(data.get("text"), analyses)
            elif operation == "warm_intros":
                companies = [*analyses.values_list("company", flat=True), *(c["name"] for c in career_tools.watched(user))]
                upload = request.FILES.get("file")
                csv = read_upload_bytes(upload).decode("utf-8-sig", "replace") if upload else ""
                result = career_leads.warm_intros(csv, companies)
            elif operation == "funded":
                result = career_leads.funded(data.get("area"), verified_intelligence.google_news_search)
            elif operation == "ideas":
                analysis = CareerJobAnalysis.objects.filter(user=user, id=data["job"]).first() if isinstance(data["job"], int) else None
                if analysis is None:
                    return Response({"detail": "Job analysis not found."}, status=status.HTTP_404_NOT_FOUND)
                result = career_leads.ideas(analysis, analyses, resume, profile,
                                            lambda payload: career_tools._ask(career_tools._reasoner(), payload, tokens=900))
            elif operation == "retro_apply":
                result = career_tools.apply_rules(user, data.get("corrections"), data.get("rules"), analyses=analyses)
            else:
                return Response({"detail": "Unknown career tool."}, status=status.HTTP_400_BAD_REQUEST)
        except (ValueError, KeyError) as exc:
            return Response({"detail": str(exc) if isinstance(exc, ValueError) else "Missing field."}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # a public board or GitHub being down, or the local model failing
            return _career_error_response(exc, "That source could not be read right now. Try again later.")
        if operation in {"open_roles", "job_sites"}:
            saved = application_book.saved_urls(user)
            result["roles"] = [{**job, "saved": application_book.url_key(job["url"]) in saved} for job in result["roles"]]
        response = Response({"result": result, **self._state(user, resume)})
        response["Cache-Control"] = "no-store, private"
        return response
