"""ASSIST2-005: a question that spans ALFRED's own records, answered by reading several of them (OpenJarvis gap, independent).

The local model picks, one step at a time, which reviewed read tool to use next; only the tools that need no record ID
are offered (financial snapshot, savings goals, family members, travel, career). A loop guard caps the steps and stops at a repeated or unknown choice.
Every read goes through assistant_tools.execute_tool, so owner isolation and its validation apply; nothing is written and
nothing leaves this PC. The answer is held to the finance scope's money rule: figures stay only when copied from a cited
source.
"""
from __future__ import annotations

import re

from .assistant_tools import TOOLS, execute_tool
from .local_embeddings import EmbeddingUnavailable

PLANNABLE = {tool.name: tool for tool in TOOLS if not tool.required and not tool.parameters}
MAX_STEPS = len(PLANNABLE)
PLAN_ASK = ('Pick the one record source, from the supplied sources, that most helps answer the question below and has not '
            'been read yet. Reply with only its ref, or with the word done when what was read is enough.\nQuestion: ')


def plan_and_read(user, query, reasoner, *, max_steps=MAX_STEPS):
    """Returns (sources, what the model may see of them, tool names read in order, why it stopped)."""
    from .hybrid_intelligence import finance_view
    from .local_ai_limits import deadline
    sources, views, read = [], [], []
    for _ in range(max_steps):
        menu = [{'ref': name, 'classification': 'read_tool', 'data': {'title': tool.title, 'already_read': name in read}}
                for name, tool in PLANNABLE.items()]
        reply = reasoner.reason({'query': PLAN_ASK + query, 'sources': menu, 'response_style': 'concise'},
                                max_output_tokens=32, deadline=deadline())
        words = re.findall(r'[\w.]+', reply if isinstance(reply, str) else '')
        choice = words[0].strip('.').lower() if words else ''
        if choice == 'done':
            return sources, views, read, 'done'
        if choice not in PLANNABLE:
            return sources, views, read, 'unclear_choice'
        if choice in read:
            return sources, views, read, 'repeated_call_stopped'
        read.append(choice)
        for source in execute_tool(user, choice, {}, consent=True):
            sources.append(source)
            views.append(finance_view(source) if PLANNABLE[choice].scope == 'finance' else source)
    return sources, views, read, 'step_limit'


def research_answer(user, query, *, local=None) -> dict:
    from .hybrid_intelligence import OllamaReasoner, answer_budget, present_answer
    from .local_ai_limits import context_bytes, context_tokens, deadline, payload_bytes

    from apps.behavioral.wellbeing import chat_helplines, crisis_in_chat
    if crisis_in_chat(query):
        from .instant_answers import _reply
        return _reply(chat_helplines(query), [], 'helpline')
    if not isinstance(query, str) or not query.strip() or len(query.encode()) > 1024:
        raise ValueError('Choose a bounded question and an owned supported source.')
    base = {'provider': 'local_evidence', 'classification': 'owner_recorded_fact', 'financial_authority': False,
            'narrative_withheld': False, 'context_omitted': 0, 'memory_retrieval_available': None}
    try:
        reasoner = local if local is not None else OllamaReasoner()
        sources, views, read, stopped = plan_and_read(user, query, reasoner)
    except EmbeddingUnavailable:
        return {**base, 'answer': 'The local AI is not answering, so ALFRED could not choose which of your records to read. Try again shortly.',
                'model_unavailable': True, 'sources': [], 'research_steps': [], 'research_stopped': 'model_unavailable'}
    if not sources:
        return {**base, 'answer': 'No records were read for this question. Ask about your money, savings goals, family, trips or Career applications.',
                'sources': [], 'research_steps': read, 'research_stopped': stopped}
    style, output_limit = answer_budget(query, 'finance')
    payload = {'query': query, 'sources': views, 'response_style': style}
    limit = context_bytes(context_tokens(reasoner), output_limit)
    while len(payload['sources']) > 1 and payload_bytes(payload) > limit:
        payload['sources'].pop()  # the first chosen source matters most
    try:
        answer = reasoner.reason(payload, max_output_tokens=output_limit, deadline=deadline())
    except EmbeddingUnavailable:
        return {**base, 'answer': 'The local AI stopped answering. The records it read are shown below.', 'model_unavailable': True,
                'sources': sources, 'research_steps': read, 'research_stopped': stopped}
    return present_answer({'answer': answer, 'provider': 'ollama', 'classification': 'ai_generated_hypothesis', 'financial_authority': False,
                           'sources': sources, 'context_omitted': len(sources) - len(payload['sources']), 'research_steps': read,
                           'research_stopped': stopped, 'local_model': getattr(reasoner, 'model', None)}, 'finance', query, asked=query)
