"""Read-only inventory checks and failure-safe generated documentation updates."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts.project_execution import GATES, ROOT, inventory, ordered, synchronize

STORIES = [f'UI2-00{n}' for n in range(1, 10)] + [f'FIN2-00{n}' for n in range(1, 7)]


class ProjectExecutionTests(TestCase):
    def fixture(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-docs-synthetic-')))
        for relative in ('README.md', 'docs/PROJECT_STATUS.md', 'docs/ALFRED_2_0_REQUIREMENTS.md', 'docs/EXECUTION_QUEUE.md'):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((ROOT / relative).read_bytes())
        return root

    def unaccepted(self, root, *stories):
        # The live ledger accepts stories over time; these tests need the given ones back at their starting state.
        path = root / 'docs/PROJECT_STATUS.md'
        text = path.read_text(encoding='utf-8')
        for story in stories:
            text = re.sub(r'^\| ' + story + r' \| [A-Z_]+ \| .*\|$', f'| {story} | UNACCEPTED | No full-story acceptance recorded. |', text, count=1, flags=re.M)
        path.write_text(text, encoding='utf-8')
        synchronize(root, write=True)
        return root

    def test_canonical_original_ids_remain_unique_and_views_are_current(self):
        rows = inventory((ROOT / 'docs/PROJECT_STATUS.md').read_text(encoding='utf-8'))
        self.assertEqual(len({r['id'] for r in rows}), 143)
        result = synchronize()
        self.assertEqual(sum(result['counts'].values()), 143)
        self.assertEqual(result['baseline'], sum(r['status'] == 'COMPLETE_VERIFIED' for r in rows))
        self.assertEqual(result["changed"], [])
        self.assertEqual(result["assistant_descoped"], 1)  # ASSIST2-018 WhatsApp channel (owner 2026-12-03); it keeps its ID
        self.assertEqual(result["assistant_defined"], 61)  # ASSIST2-026..033 (owner 2026-12-23); ASSIST2-025 alarms and everyday tasks (owner 2026-12-23); ASSIST2-024 wake word (owner 2026-12-22); APP2-001..015 phone-app stories (owner 2026-12-03); 21 from a comparison, Web Push, WhatsApp import, ALFRED Link L1-L5 and AI speed S1-S7 (owner 2026-12-03); LINK2-006 phone chat
        self.assertEqual((result["life_defined"], result["life_accepted"]), (75, 0))  # the former 3.0 list (owner 2026-12-31)

    def test_ready_scope_with_acceptance_note_remains_eligible(self):
        root = self.fixture()
        first = synchronize(root, write=True)['next_task']
        with patch.dict(GATES, {first: 'READY_FOR_SCOPED_INSPECTION: next bounded acceptance scope'}):
            self.assertEqual(synchronize(root, write=True)['next_task'], first)

    def test_unknown_and_duplicate_baseline_rows_fail_closed(self):
        row = '### DOC-01 — Synthetic capability\n\n**COMPLETE_VERIFIED** · Documents · P1.\n- Source: synthetic\n'
        with self.assertRaises(ValueError):
            inventory(row + row, expected=2)
        with self.assertRaises(ValueError):
            inventory(row.replace('COMPLETE_VERIFIED', 'ASSUMED_COMPLETE'), expected=1)

    def test_phase_order_keeps_unaccepted_before_partial_blocked_missing(self):
        statuses = ['NOT_IMPLEMENTED', 'PARTIALLY_IMPLEMENTED', 'BLOCKED_EXTERNAL', 'IMPLEMENTED_NOT_ACCEPTED', 'BLOCKED_APPROVAL']
        rows = [dict(id='DOC-'+str(i), prefix='DOC', priority=2, status=status) for i, status in enumerate(statuses, 1)]
        result = [r['status'] for r in ordered(rows)]
        self.assertEqual(result[0], 'IMPLEMENTED_NOT_ACCEPTED')
        self.assertEqual(result[1], 'PARTIALLY_IMPLEMENTED')
        self.assertEqual(set(result[2:4]), {'BLOCKED_EXTERNAL', 'BLOCKED_APPROVAL'})
        self.assertEqual(result[-1], 'NOT_IMPLEMENTED')

    def test_owner_deferred_council_follows_every_other_phase(self):
        rows = [dict(id='COUNCIL-1', prefix='COUNCIL', priority=0, status='IMPLEMENTED_NOT_ACCEPTED'),
                dict(id='DOC-9', prefix='DOC', priority=3, status='NOT_IMPLEMENTED')]
        self.assertEqual([r['id'] for r in ordered(rows)], ['DOC-9', 'COUNCIL-1'])

    def test_check_is_read_only_even_when_counts_are_stale(self):
        root = self.fixture()
        path = root / 'docs/PROJECT_STATUS.md'
        path.write_text(path.read_text(encoding='utf-8').replace('**COMPLETE_VERIFIED**', '**IMPLEMENTED_NOT_ACCEPTED**', 1), encoding='utf-8')
        before = {p: p.read_bytes() for p in root.rglob('*.md')}
        with self.assertRaises(ValueError):
            synchronize(root)
        self.assertEqual(before, {p: p.read_bytes() for p in root.rglob('*.md')})
        synchronize(root, write=True)
        self.assertEqual(synchronize(root)['changed'], [])

    def test_unknown_dependency_does_not_write_any_document(self):
        root = self.fixture()
        path = root / 'docs/ALFRED_2_0_REQUIREMENTS.md'
        path.write_text(path.read_text(encoding='utf-8').replace('| LOAN-07 | FIN-07 |', '| LOAN-07 | UNKNOWN-99 |'), encoding='utf-8')
        before = (root / 'README.md').read_bytes()
        with self.assertRaises(ValueError):
            synchronize(root, write=True)
        self.assertEqual((root / 'README.md').read_bytes(), before)

    def test_extension_acceptance_requires_evidence_and_survives_regeneration(self):
        root = self.fixture()
        self.unaccepted(root, 'CAREER2-001', 'CAREER2-002', *(f'TRAVEL2-00{n}' for n in range(1, 6)),
                        'INVEST2-001', 'INVEST2-002', *(f'WEALTH2-00{n}' for n in range(1, 5)))  # the owner accepted all 13 on 2026-12-17
        path = root / 'docs/PROJECT_STATUS.md'
        original = path.read_text(encoding='utf-8')
        old = '| CAREER2-001 | UNACCEPTED | No full-story acceptance recorded. |'
        path.write_text(original.replace(old, '| CAREER2-001 | ACCEPTED | No evidence |'), encoding='utf-8')
        with self.assertRaises(ValueError):
            synchronize(root, write=True)
        path.write_text(original.replace(old, '| CAREER2-001 | ACCEPTED | [Synthetic reviewed source receipt](synthetic.json) |'), encoding='utf-8')
        result = synchronize(root, write=True)
        self.assertEqual(result['extensions_accepted'], 1)
        self.assertEqual(synchronize(root)['extensions_accepted'], 1)
        self.assertIn('1/13 accepted', (root / 'README.md').read_text(encoding='utf-8'))

    def test_duplicate_extension_ids_are_rejected(self):
        root = self.fixture()
        path = root / 'docs/ALFRED_2_0_REQUIREMENTS.md'
        path.write_text(path.read_text(encoding='utf-8').replace('| CAREER2-002 | Recruiter', '| CAREER2-001 | Recruiter'), encoding='utf-8')
        with self.assertRaises(ValueError):
            synchronize(root, write=True)

    def test_dependency_cycle_is_rejected_before_writes(self):
        root = self.fixture()
        path = root / 'docs/ALFRED_2_0_REQUIREMENTS.md'
        path.write_text(path.read_text(encoding='utf-8').replace('| LOAN-07 | FIN-07 |', '| LOAN-07 | LOAN-07 |'), encoding='utf-8')
        with self.assertRaises(ValueError):
            synchronize(root, write=True)

    def test_replacing_original_id_is_rejected_even_with_143_rows(self):
        root = self.fixture()
        path = root / 'docs/PROJECT_STATUS.md'
        path.write_text(path.read_text(encoding='utf-8').replace('### FIN-01 —', '### FIN-99 —'), encoding='utf-8')
        with self.assertRaises(ValueError):
            synchronize(root, write=True)

    def test_missing_original_catalog_cannot_be_silently_recreated(self):
        root = self.fixture()
        path = root / 'docs/ALFRED_2_0_REQUIREMENTS.md'
        text = path.read_text(encoding='utf-8')
        first, rest = text.split('<!-- BEGIN BASELINE INTENT INDEX -->')
        _, last = rest.split('<!-- END BASELINE INTENT INDEX -->')
        path.write_text(first + '<!-- BEGIN BASELINE INTENT INDEX -->\n<!-- END BASELINE INTENT INDEX -->' + last, encoding='utf-8')
        with self.assertRaises(ValueError):
            synchronize(root, write=True)

    def test_completion_stories_are_a_separate_ledger_and_need_evidence(self):
        root = self.unaccepted(self.fixture(), *STORIES)
        path = root / 'docs/PROJECT_STATUS.md'
        original = path.read_text(encoding='utf-8')
        old = '| UI2-001 | UNACCEPTED | No full-story acceptance recorded. |'
        path.write_text(original.replace(old, '| UI2-001 | ACCEPTED | No evidence |'), encoding='utf-8')
        with self.assertRaises(ValueError):
            synchronize(root, write=True)
        path.write_text(original.replace(old, '| UI2-001 | ACCEPTED | [Synthetic reviewed source receipt](synthetic.json) |'), encoding='utf-8')
        result = synchronize(root, write=True)
        self.assertEqual((result['completion_accepted'], result['completion_defined']), (1, 15))
        self.assertEqual((result['extensions_defined'], sum(result['counts'].values())), (13, 143))
        self.assertIn('1/15 accepted', (root / 'README.md').read_text(encoding='utf-8'))

    def test_completion_story_waits_only_for_the_stories_it_names(self):
        root = self.unaccepted(self.fixture(), *STORIES)
        synchronize(root, write=True)
        queue = (root / 'docs/EXECUTION_QUEUE.md').read_text(encoding='utf-8')
        self.assertRegex(queue, r'\| UI2-002 \|.*\| BLOCKED_DEPENDENCY: UI2-001 \|')
        self.assertRegex(queue, r'\| FIN2-005 \|.*\| BLOCKED_DEPENDENCY: FIN2-004 \|')
        self.assertRegex(queue, r'\| FIN2-001 \|.*\| READY_FOR_SCOPED_INSPECTION \|')

    def test_unknown_completion_story_dependency_is_rejected(self):
        root = self.fixture()
        path = root / 'docs/ALFRED_2_0_REQUIREMENTS.md'
        path.write_text(path.read_text(encoding='utf-8').replace('| UI2-002 | Activity-based navigation; entries only for features that exist | UI2-001 |',
                                                                 '| UI2-002 | Activity-based navigation; entries only for features that exist | UI2-099 |'), encoding='utf-8')
        with self.assertRaises(ValueError):
            synchronize(root, write=True)
