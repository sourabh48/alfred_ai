from time import monotonic

from apps.ml_engine.core.alfred_router import alfred_router
from apps.ml_engine.runtime_control import build_runtime_status, grant_training_consent, revoke_training_consent
from apps.ml_engine.training.orchestrator import run_training_cycle, training_health_snapshot, serving_readiness_snapshot
from apps.expenses.services.financial_intelligence import build_financial_intelligence

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied, ValidationError
from apps.ml_engine.behavior.behavior_signature import behavior_signature
from apps.ml_engine.behavior.anomaly_detector import anomaly_detector
from apps.ml_engine.behavior.personalizer import personalizer
from apps.ml_engine.behavior.insight_generator import insight_generator
from .memory import MemoryAPI, memory_store
from apps.ml_engine.services.hybrid_intelligence import hybrid_answer, OllamaReasoner
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable

class EmotionalSpendAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        payload = request.data.copy()
        payload["user"] = request.user
        result = alfred_router.route("emotional-spend", payload)
        return Response(result)

class AlfredExplainAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        payload = request.data

        expenses = payload.get("expenses", [])
        stress = payload.get("stress", [])
        prediction = payload.get("prediction", 0)

        sig = behavior_signature.generate_signature(expenses, stress)

        expense_spike, amount = anomaly_detector.detect_expense_spike(expenses)
        anomalies = {
            "expense_spike": expense_spike,
            "spike_amount": amount
        }

        insights = insight_generator.generate_insights(sig, anomalies)

        tone = personalizer.personalize_ai_tone(sig["stress_avg"])

        return Response({
            "signature": sig,
            "anomalies": anomalies,
            "insights": insights,
            "recommended_tone": tone
        })


class AlfredPersonalInsightsAPI(MemoryAPI):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.loans.models import LoanClosureDocument
        from apps.expenses.services.statement_evidence import choices
        from apps.ml_engine.services.canonical_evidence import choices as financial_choices
        intelligence = {} if request.query_params.get('assistant_status') == '1' else dict(build_financial_intelligence(request.user))
        intelligence['assistant_documents']=[{'id':identity,'label':f'Verified loan closure #{identity}'} for identity in
            LoanClosureDocument.objects.filter(loan__user=request.user,verification_status='verified').order_by('-id').values_list('id',flat=True)[:20]]
        intelligence['assistant_statement_records']=choices(request.user)
        intelligence['assistant_financial_records']=financial_choices(request.user)
        if request.query_params.get('assistant_status') == '1':
            try:
                OllamaReasoner()._digest(deadline=monotonic()+1)
                intelligence['local_model_status'] = 'available'
            except EmbeddingUnavailable:
                intelligence['local_model_status'] = 'unavailable'
        return Response(intelligence)

    def post(self,request):
        data=self.payload(('query','scope','document_id','transaction_id','record_type','record_id','selected_documents','source_catalog','selected_records','cloud_consent','query_sensitivity',
                           'conversation_id','conversation_revision','request_id','answer_style','page_context','web_search','provider'))
        return self.answer(request, data)

    def answer(self, request, data, *, stream=None, still_signed_in=None):
        """still_signed_in replaces the PC session check for a paired phone (LINK2-006), which has no Django session."""
        from ..services.answer_trace import how
        from ..services.hybrid_intelligence import answer_budget, validate_dialogue
        from .conversations import current_session
        session_check = still_signed_in or (lambda: current_session(request))
        answer_budget('', data.get('scope', 'general'), data.get('answer_style', 'auto'))
        conversation_context = data.get('page_context', [])
        if 'page_context' in data:
            if (not isinstance(conversation_context, list) or data.get('scope','general') != 'general'
                    or data.get('cloud_consent',False) is not False
                    or {'conversation_id','conversation_revision','request_id'} & set(data)):
                raise ValueError('Page dialogue is restricted to unsaved local general chat.')
            validate_dialogue(conversation_context, 'general', False)
        page_only_question=data.get('scope') in ('financial_document','career','research')
        if page_only_question:
            session_check()
            if data.get('conversation_id') is not None: raise ValueError('This source is page-only; conversation persistence is not supported.')
        store = None if page_only_question else memory_store()
        if stream is not None: store.embedder.cancellation = stream
        identity = data.get('conversation_id')
        history_fields = {'conversation_id','conversation_revision','request_id'}
        if identity is None and history_fields & set(data): raise ValueError()
        if identity is not None:
            from ..services.conversation_history import ConversationHistory, ConversationPermission
            if data.get('cloud_consent', False) is not False: raise ConversationPermission()
            session_check()
            history = ConversationHistory(store)
            question = dict(query=data.get('query'), scope=data.get('scope','general'), document_id=data.get('document_id'))
            if data.get('answer_style', 'auto') != 'auto': question['answer_style'] = data['answer_style']
            if data.get('web_search', False) is not False: question['web_search'] = data['web_search']
            if 'transaction_id' in data: question['transaction_id']=data['transaction_id']
            for key in ('record_type','record_id','selected_documents','source_catalog'):
                if key in data: question[key]=data[key]
            generation, saved = history.prepare(request.user, identity, data.get('conversation_revision'), data.get('request_id'), question)
            if saved:
                record = history.get(request.user, identity)
                session_check()
                return Response({**saved, 'historical':True, 'conversation':{'id':identity, 'revision':record['revision']}, 'how':how(saved)})
            if data.get('scope', 'general') == 'general':
                conversation_context = history.context(request.user, identity, data.get('conversation_revision'), generation)
        local = {}
        if stream is not None:
            from ..services import hybrid_intelligence
            local['local'] = hybrid_intelligence.OllamaReasoner(stream=stream)
        try:
            if data.get('scope') == 'research':  # ASSIST2-005: reads several of the owner's records; local and page-only
                from ..services.cross_research import research_answer
                extra = set(data) - {'query', 'scope', 'answer_style', 'cloud_consent', 'query_sensitivity', 'provider'}
                if extra or data.get('cloud_consent', False) is not False or data.get('provider', 'local') != 'local':
                    raise ValueError('Research across your records is local and takes only a question.')
                result = research_answer(request.user, data.get('query'), **local)
            else:
                result = hybrid_answer(store,request.user,data.get('query'),scope=data.get('scope','general'),
                    document_id=data.get('document_id'),transaction_id=data.get('transaction_id'),record_type=data.get('record_type'),record_id=data.get('record_id'),
                    selected_documents=data.get('selected_documents'),source_catalog=data.get('source_catalog'),selected_records=data.get('selected_records'),cloud_consent=data.get('cloud_consent',False),
                    query_sensitivity=data.get('query_sensitivity','sensitive'), conversation_context=conversation_context,
                    answer_style=data.get('answer_style','auto'), web_search=data.get('web_search',False), provider=data.get('provider','local'), **local)
        finally:
            if page_only_question: session_check()
        from alfred_ai.services import usage_analytics
        if result.get('provider') == 'ollama':
            usage_analytics.record('assistant_answered', {'scope': data.get('scope', 'general'), 'model': usage_analytics.model_tier(result.get('local_model')),
                'seconds': result.get('answer_seconds'), 'thinking': result.get('local_thinking'), 'web_results': any(
                    isinstance(item, dict) and item.get('classification') == 'public_web_result' for item in result.get('sources', []))})
        if identity is not None:
            def check_history():
                if stream is not None: stream.check()
                session_check()
            check_history()
            revision = data.get('conversation_revision')
            if result['provider']!='local_evidence':
                revision = history.append(request.user, identity, revision, data.get('request_id'), question, result, generation,
                    check=check_history if stream is not None else None)
                from ..services.noticed_facts import soon
                from apps.behavioral.wellbeing import crisis_in_chat
                if not crisis_in_chat(data.get('query')): soon(request.user, identity, data.get('request_id'), data.get('query'))  # ASSIST2-028
            result = {**result, 'conversation':{'id':identity, 'revision':revision}, 'conversation_saved':result['provider']!='local_evidence'}
        return Response({**result, 'how':how(result)})  # APP2-004, never saved with the answer


class MLRuntimeStatusAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if 'serving_readiness' in request.query_params:
            if set(request.query_params)!={'serving_readiness'} or request.query_params.getlist('serving_readiness')!=['1']:
                raise ValidationError('Use serving_readiness=1 without other parameters.')
            try:
                response=Response(serving_readiness_snapshot())
            except Exception as exc:
                from alfred_ai.services.api_errors import safe_error_response
                response=safe_error_response(exc,'Local model readiness is unavailable. No training or provider changes were made.',logger_name=__name__,status_code=503)
            response['Cache-Control']='no-store, private'
            return response
        payload = build_runtime_status(request.user)
        payload["training_health"] = training_health_snapshot()
        return Response(payload)


class MLRuntimeControlAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not request.user.is_superuser:
            raise PermissionDenied("Only superusers can manage ALFRED training startup.")

        action = str(request.data.get("action") or "").strip().lower()
        if action == "approve":
            grant_training_consent(request.user)
            return Response(
                {
                    "detail": "ALFRED startup auto-training has been approved for this environment.",
                    "status": build_runtime_status(request.user),
                }
            )
        if action == "revoke":
            revoke_training_consent(request.user)
            return Response(
                {
                    "detail": "ALFRED startup auto-training approval has been revoked.",
                    "status": build_runtime_status(request.user),
                }
            )
        if action == "run_now":
            status = build_runtime_status(request.user)
            if not status["approval"]["granted"]:
                raise ValidationError({"detail": "Approve startup training first."})
            if not status["runtime"]["ready"]:
                raise ValidationError({"detail": status["runtime"]["reason"] or "Training runtime is unavailable."})
            result = run_training_cycle(trigger="superuser_manual", force=True)
            return Response(
                {
                    "detail": "ALFRED training cycle finished.",
                    "status": build_runtime_status(request.user),
                    "training_result": result,
                }
            )
        raise ValidationError({"detail": "Unsupported action."})
