from .research import ResearchExportAPI, ResearchRunAPI, ResearchRunsAPI, ResearchSitesAPI
from django.urls import path
from .household import HomeListCodeAPI, VoiceNotesAPI, KitchenAPI, BillCodeAPI, BillReadAPI, BillsAPI, HouseholdAPI, ScamCheckAPI, ThingsImportAPI, BeforeTripAPI, CommuteAPI, CommuteTransitAPI, LifeEventsAPI, ShoppingAPI, FamilyCalendarAPI, LeaveAPI, OutageReadAPI, OutagesAPI, PhotoFrameAPI, BreachAPI, ComplaintsAPI, RecallAPI, SchemesAPI, PublishingAPI, CardRewardsAPI, TaxFilingAPI, TaxStatementAPI
from ..services import decisions, home_lists, preferences
from .assistant_actions import AssistantRulesAPI, NotesFolderAPI, AlarmAPI, AssistantActionCancelAPI, AssistantActionConfirmAPI, AssistantActionProposeAPI, ChatRemindersAPI, TaskBotsAPI
from .image_questions import ImageQuestionAPI, ReceiptCardAPI, TranslateAPI
from .daily_digest import BriefingAPI, DailyDigestAPI, UpdateCheckAPI
from .mcp_tools import MCPServersAPI
from .home_control import HomeAssistantAPI
from .assistant_tools import AssistantToolCatalogAPI
from .corrections import CorrectionDetailAPI, CorrectionsAPI
from .speech import SpeechSpeakAPI, SpeechStatusAPI, SpeechTranscribeAPI, SpeechWakeAPI
from .chat_stream import LocalChatStreamAPI
from .statements import StatementEvidenceAPI
from .investment_evidence import InvestmentEvidenceAPI
from .loan_evidence import LoanEvidenceAPI
from .financial_evidence import FinancialEvidenceAPI, FinancialSourcePageAPI, ClosureEvidenceAPI, DocumentRecordPageAPI, DocumentKnowledgeSearchAPI
from .views import AlfredExplainAPI, AlfredPersonalInsightsAPI, EmotionalSpendAPI, MLRuntimeControlAPI, MLRuntimeStatusAPI
from .memory import MemoryCollectionAPI, MemoryDetailAPI, MemoryRetentionAPI, MemoryResetAPI, MemoryRestoreAPI, MemoryRetrieveAPI, MemorySyncAPI, MemoryReasoningAPI, MemoryReasoningKeyAPI, MemoryLearningAPI
from .memory import KnowledgeHubAPI
from .conversations import ConversationPolicyAPI, ConversationCollectionAPI, ConversationDetailAPI, ConversationClearAPI, ConversationSearchAPI
from .document_corpus import DocumentCorpusAPI, DocumentCorpusSearchAPI, DocumentCorpusDetailAPI, DocumentCorpusUploadAPI, DocumentCorpusOriginalAPI, DocumentCorpusQuestionAPI

urlpatterns = [
    path('tools/', AssistantToolCatalogAPI.as_view()),
    path('document-corpus/', DocumentCorpusAPI.as_view()),
    path('document-corpus/search/', DocumentCorpusSearchAPI.as_view()),
    path('document-corpus/question/', DocumentCorpusQuestionAPI.as_view()),
    path('document-corpus/upload/', DocumentCorpusUploadAPI.as_view()),
    path('document-corpus/<str:identity>/original/', DocumentCorpusOriginalAPI.as_view()),
    path('document-corpus/<str:identity>/', DocumentCorpusDetailAPI.as_view()),
    path('financial-documents/<str:kind>/<int:document_id>/search/', DocumentKnowledgeSearchAPI.as_view()),
    path('financial-documents/<str:kind>/', DocumentRecordPageAPI.as_view()),
    path('financial-documents/<str:kind>/<int:document_id>/', DocumentRecordPageAPI.as_view()),
    path('loan-evidence/<int:document_id>/<int:identity>/', LoanEvidenceAPI.as_view()),
    path('investment-evidence/<int:document_id>/<int:identity>/', InvestmentEvidenceAPI.as_view()),
    path('closure-evidence/<int:identity>/', ClosureEvidenceAPI.as_view()),
    path('financial-evidence/', FinancialEvidenceAPI.as_view()),
    path('financial-evidence/<str:kind>/<int:identity>/documents/', FinancialSourcePageAPI.as_view()),
    path('financial-evidence/<str:kind>/<int:identity>/', FinancialEvidenceAPI.as_view()),
    path('statement-evidence/', StatementEvidenceAPI.as_view()),
    path('statement-evidence/<int:identity>/', StatementEvidenceAPI.as_view()),
    path("corrections/", CorrectionsAPI.as_view()),
    path("corrections/<str:identity>/", CorrectionDetailAPI.as_view()),
    path("conversations/policy/", ConversationPolicyAPI.as_view()),
    path("conversations/clear/", ConversationClearAPI.as_view()),
    path("conversations/search/", ConversationSearchAPI.as_view()),
    path("conversations/", ConversationCollectionAPI.as_view()),
    path("conversations/<str:identity>/", ConversationDetailAPI.as_view()),
    path("memories/", MemoryCollectionAPI.as_view()),
    path("memories/reset/", MemoryResetAPI.as_view()),
    path("memories/retention/", MemoryRetentionAPI.as_view()),
    path("memories/restore/", MemoryRestoreAPI.as_view()),
    path("memories/retrieve/", MemoryRetrieveAPI.as_view()),
    path("memories/sync/", MemorySyncAPI.as_view()),
    path("memories/reason/", MemoryReasoningAPI.as_view()),
    path("memories/reason/key/", MemoryReasoningKeyAPI.as_view()),
    path("memories/learning/", MemoryLearningAPI.as_view()),
    path("memories/hub/", KnowledgeHubAPI.as_view()),
    path("memories/<str:identity>/", MemoryDetailAPI.as_view()),
    path("actions/propose/", AssistantActionProposeAPI.as_view()),
    path("actions/confirm/", AssistantActionConfirmAPI.as_view()),
    path("actions/receipt/", ReceiptCardAPI.as_view()),
    path("actions/cancel/", AssistantActionCancelAPI.as_view()),
    path("bots/", TaskBotsAPI.as_view()),
    path("research/", ResearchRunsAPI.as_view()),
    path("research/sites/", ResearchSitesAPI.as_view()),
    path("research/<int:run_id>/", ResearchRunAPI.as_view()),
    path("research/<int:run_id>/export/", ResearchExportAPI.as_view()),
    path("reminders/", ChatRemindersAPI.as_view()),
    path("household/", HouseholdAPI.as_view()),
    path("household/import/", ThingsImportAPI.as_view()),
    path("home-lists/", HouseholdAPI.as_view(service=home_lists)),
    path("home-lists/<str:key>/<str:identity>/code/", HomeListCodeAPI.as_view()),
    path("card-rewards/", CardRewardsAPI.as_view()),
    path("tax-filing/", TaxFilingAPI.as_view()),
    path("tax-filing/read/", TaxStatementAPI.as_view()),
    path("bills/", BillsAPI.as_view()),
    path("bills/read/", BillReadAPI.as_view()),
    path("bills/<str:identity>/code/", BillCodeAPI.as_view()),
    path("kitchen/", KitchenAPI.as_view()),
    path("shopping/", ShoppingAPI.as_view()),
    path("commute/", CommuteAPI.as_view()),
    path("commute/transit/", CommuteTransitAPI.as_view()),
    path("events/", LifeEventsAPI.as_view()),
    path("before-trip/<int:pk>/", BeforeTripAPI.as_view()),
    path("voice-notes/", VoiceNotesAPI.as_view()),
    path("recalls/", RecallAPI.as_view()),
    path("password-check/", BreachAPI.as_view()),
    path("schemes/", SchemesAPI.as_view()),
    path("complaints/", ComplaintsAPI.as_view()),
    path("publishing/", PublishingAPI.as_view()),
    path("preferences/", HouseholdAPI.as_view(service=preferences)),
    path("decisions/", HouseholdAPI.as_view(service=decisions)),
    path("family-calendar/", FamilyCalendarAPI.as_view()),
    path("leave/", LeaveAPI.as_view()),
    path("outages/", OutagesAPI.as_view()),
    path("outages/read/", OutageReadAPI.as_view()),
    path("photo-frame/", PhotoFrameAPI.as_view()),
    path("scam-check/", ScamCheckAPI.as_view()),
    path("alarms/", AlarmAPI.as_view()),
    path("rules/", AssistantRulesAPI.as_view()),
    path("notes-folder/", NotesFolderAPI.as_view()),
    path("image-question/", ImageQuestionAPI.as_view()),
    path("translate/", TranslateAPI.as_view()),
    path("digest/", DailyDigestAPI.as_view()),
    path("briefing/", BriefingAPI.as_view()),
    path("update-check/", UpdateCheckAPI.as_view()),
    path("mcp-servers/", MCPServersAPI.as_view()),
    path("home-assistant/", HomeAssistantAPI.as_view()),
    path("speech/status/", SpeechStatusAPI.as_view()),
    path("speech/transcribe/", SpeechTranscribeAPI.as_view()),
    path("speech/speak/", SpeechSpeakAPI.as_view()),
    path("speech/wake/", SpeechWakeAPI.as_view()),
    path("emotion/", EmotionalSpendAPI.as_view()),
    path("explain/", AlfredExplainAPI.as_view()),
    path("personal-insights/", AlfredPersonalInsightsAPI.as_view()),
    path("personal-insights/stream/", LocalChatStreamAPI.as_view()),
    path("runtime-status/", MLRuntimeStatusAPI.as_view()),
    path("runtime-control/", MLRuntimeControlAPI.as_view()),
]
