"""Revive (살리기): marked additions, user selection and core check, with a fake model only."""
# ruff: noqa: E402
from __future__ import annotations
import contextlib
import copy
import http.client
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unicodedata
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from clearwrite import cli, revive as rv, rhythm
from clearwrite.core import InputError, text_hash
from clearwrite.personas import PERSONAS, persona_instruction
from clearwrite.ui import Server

SOURCE = ('나는 밤 11시 40분에 정류장에 도착했다. 버스는 약 7분 후에 온다고 표시되어 있었다. '
          '버스는 2분 늦게 왔다. 결국 오늘 하루가 생각보다 나쁘지 않았다고 생각했다.')
DECOMPOSED = {'items': [
    {'type': 'event', 'summary': '밤에 정류장에 도착함', 'quote': '밤 11시 40분에 정류장에 도착했다', 'modality': 'none'},
    {'type': 'ending', 'summary': '하루가 나쁘지 않았다고 판단함', 'quote': '오늘 하루가 생각보다 나쁘지 않았다고',
     'modality': 'negation'},
    {'type': 'claim', 'summary': '원문에 없는 인용', 'quote': '원문에 없는 문장', 'modality': 'none'},
]}


def seg(text, origin='rewritten', covers=(), kind='none', para=False, fp=False, reason=''):
    return {'text': text, 'origin': origin, 'covers': list(covers), 'starts_paragraph': para,
            'addition_kind': kind, 'reason': reason, 'first_person_experience': fp}


GOOD_DRAFT = {'segments': [
    seg('밤 11시 40분. 나는 정류장에 도착했다.', covers=['K1']),
    seg('주머니 속 손끝이 시렸다.', 'added', kind='detail', reason='추위를 감각으로'),
    seg('버스는 약 7분 후에 온다고 떠 있었다. 버스는 2분 늦게 왔다.', para=True),
    seg('나는 그날 밤 편의점에 들러 우유를 샀다.', 'added', kind='scene', reason='장면'),
    seg('오늘 하루가 생각보다 나쁘지 않았다고 생각했다.', covers=['K2']),
], 'voice_features': []}
GOOD_CHECK = {'items': [{'id': 'K1', 'verdict': 'kept', 'segments': [1], 'note': ''},
                        {'id': 'K2', 'verdict': 'kept', 'segments': [5], 'note': ''}]}


class FakeModel:
    def __init__(self, draft=None, check=None, core=None):
        self.draft, self.check, self.core = draft or GOOD_DRAFT, check or GOOD_CHECK, core or DECOMPOSED
        self.calls = []

    def __call__(self, info, prompt, folder, model, timeout, cancel, schema):
        task = json.loads(prompt)
        self.calls.append(task)
        return copy.deepcopy({'revive_decompose': self.core, 'revive_rewrite': self.draft,
                              'revive_core_check': self.check}[task['task']])


def run(genre='essay', source='ai', **kw):
    fake = kw.pop('fake', None) or FakeModel()
    report = rv.revive(kw.pop('text', SOURCE), source=source, genre=genre, backend='claude', allow_model=True,
                       runner=fake, **kw)
    return report, fake


class SettingsTests(unittest.TestCase):
    def test_genre_defaults_are_marked_uncalibrated(self):
        blog, essay, fiction = (rv.resolve_settings('ai', g) for g in ('blog', 'essay', 'fiction'))
        self.assertEqual([s['strength'] for s in (blog, essay, fiction)], ['weak', 'strong', 'strong'])
        self.assertEqual([s['addition_limit'] for s in (blog, essay, fiction)], [.20, .30, .40])
        self.assertEqual([s['additions_default_selected'] for s in (blog, essay, fiction)], [False, False, True])
        self.assertEqual(essay['rhythm_target'], {'sentence_len_cv': [.5, .65], 'short_share': [.15, .25]})
        for s in (blog, essay, fiction):
            self.assertFalse(s['calibrated'])
            self.assertIn('미검증', s['note'])

    def test_notice_technical_academic_and_off_are_blocked_whatever_the_strength(self):
        for genre in ('notice', 'technical', 'academic'):
            for strength in ('auto', 'weak', 'strong'):
                with self.assertRaises(rv.ReviveBlocked):
                    rv.resolve_settings('ai', genre, strength)
        with self.assertRaises(rv.ReviveBlocked):
            rv.resolve_settings('human', 'fiction', 'off')

    def test_blocked_genre_calls_no_model(self):
        fake = FakeModel()
        with self.assertRaises(rv.ReviveBlocked):
            run('notice', fake=fake)
        self.assertEqual(fake.calls, [])

    def test_weak_caps_additions_and_length(self):
        weak = rv.resolve_settings('ai', 'fiction', 'weak')
        self.assertEqual((weak['addition_limit'], weak['length_range']), (.10, [.9, 1.2]))

    def test_source_kind_is_required_and_not_guessed(self):
        for source in (None, '', 'auto'):
            with self.assertRaises(InputError):
                rv.resolve_settings(source, 'essay')

    def test_consent_and_backend_are_required_before_any_call(self):
        fake = FakeModel()
        with self.assertRaises(InputError):
            rv.revive(SOURCE, source='ai', genre='essay', backend='claude', allow_model=False, runner=fake)
        with self.assertRaises(InputError):
            rv.revive(SOURCE, source='ai', genre='essay', backend='builtin', allow_model=True, runner=fake)
        self.assertEqual(fake.calls, [])

    def test_voice_sample_is_for_human_text_only(self):
        with self.assertRaises(InputError):
            run(voice='다른 글 샘플입니다.')


class FirstPersonPolicyTests(unittest.TestCase):
    def test_policy_lives_in_one_place_and_follows_the_owner_decision(self):
        # 2026-12-19: first-person experience additions are allowed as opt-in candidates.
        self.assertIn('2026-12-19', rv.FIRST_PERSON_POLICY['decision'])
        self.assertEqual(rv.FIRST_PERSON_POLICY['action'], 'opt_in')
        self.assertEqual(rv.first_person_policy()['genres'], ['blog', 'essay'])

    def test_opt_in_marks_and_never_selects_by_default(self):
        report, _ = run('essay')
        scene = report['additions'][1]
        self.assertTrue(scene['first_person_experience'])
        self.assertEqual(scene['first_person_detected_by'], ['engine'])
        self.assertFalse(scene['default_selected'])
        self.assertTrue(scene['selectable'])
        self.assertIn('고를 때만 들어갑니다', scene['warnings'][0])
        self.assertFalse(report['additions'][0]['first_person_experience'])
        chosen = rv.select_additions(report, '2')
        self.assertEqual(chosen['kept_first_person'], [2])
        self.assertTrue(chosen['notices'])

    def test_model_flag_alone_also_classifies(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][1] = seg('바람이 찼다.', 'added', kind='detail', fp=True)
        report, _ = run('blog', fake=FakeModel(draft=draft))
        self.assertEqual(report['additions'][0]['first_person_detected_by'], ['model'])

    def test_fiction_narrator_is_not_the_writer(self):
        report, _ = run('fiction')
        self.assertFalse(any(a['first_person_experience'] or a['first_person_detected_by'] for a in report['additions']))
        self.assertEqual(report['default_selected_additions'], [1, 2])

    def test_block_and_allow_switch_from_the_single_setting(self):
        with mock.patch.dict(rv.FIRST_PERSON_POLICY, {'action': 'block'}):
            report, _ = run('essay')
            self.assertFalse(report['additions'][1]['selectable'])
            with self.assertRaises(InputError):
                rv.select_additions(report, '2')
        with mock.patch.dict(rv.FIRST_PERSON_POLICY, {'action': 'allow', 'genres': ('fiction',)}):
            report, _ = run('fiction')
            self.assertTrue(report['additions'][1]['first_person_experience'])
            self.assertTrue(report['additions'][1]['default_selected'])


class CoreTests(unittest.TestCase):
    def test_core_quotes_must_exist_and_engine_items_are_always_added(self):
        warnings = []
        core = rv.validate_core(SOURCE, DECOMPOSED, terms=('정류장',), warnings=warnings)
        types = [i['type'] for i in core['items']]
        self.assertEqual(types[:2], ['event', 'ending'])
        self.assertTrue(any('원문에 없어' in w for w in warnings))
        numbers = {i['token']: i['count'] for i in core['items'] if i['type'] == 'number'}
        self.assertEqual(numbers, {'11시': 1, '40분': 1, '7분': 1, '2분': 1})
        self.assertIn('term', types)
        self.assertEqual([i['id'] for i in core['items']], [f'K{n}' for n in range(1, len(types) + 1)])

    def test_supplied_core_cannot_drop_engine_items_or_belong_to_another_text(self):
        core = rv.validate_core(SOURCE, DECOMPOSED)
        edited = {**core, 'items': [i for i in core['items'] if i['origin'] != 'engine']}
        again = rv.validate_core(SOURCE, edited)
        self.assertEqual(sum(i['origin'] == 'engine' for i in again['items']), 4)
        with self.assertRaises(InputError):
            rv.validate_core(SOURCE + ' ', core)

    def test_supplied_core_skips_decompose(self):
        core = rv.validate_core(SOURCE, DECOMPOSED)
        report, fake = run(core=core)
        self.assertEqual([c['task'] for c in fake.calls], ['revive_rewrite', 'revive_core_check'])
        self.assertEqual((report['model_requests'], report['core_origin']), (2, 'supplied'))


class DraftTests(unittest.TestCase):
    def test_bad_segments_are_rejected(self):
        core = rv.validate_core(SOURCE, DECOMPOSED)
        for bad in ({'segments': []}, {'segments': [{'text': '가', 'origin': 'invented'}]},
                    {'segments': [{'text': '가', 'origin': 'added'}]}, {'segments': [{'text': '', 'origin': 'kept'}]}):
            with self.assertRaises(InputError):
                rv.validate_draft(SOURCE, bad, core)

    def test_unknown_cover_ids_and_unquoted_voice_features_are_dropped(self):
        core = rv.validate_core(SOURCE, DECOMPOSED)
        warnings = []
        draft = rv.validate_draft(SOURCE, {'segments': [seg('가나다.', covers=['K1', 'K99'])],
                                           'voice_features': [{'feature': '짧은 단정문', 'quote': '버스는 2분 늦게 왔다'},
                                                              {'feature': '지어낸 인용', 'quote': '없는 문장'}]},
                                  core, warnings=warnings)
        self.assertEqual(draft['segments'][0]['covers'], ['K1'])
        self.assertEqual(len(draft['voice_features']), 1)
        self.assertEqual(len(warnings), 2)

    def test_assembly_moves_a_paragraph_break_from_a_removed_addition(self):
        segments = [{'n': 1, 'text': 'A.', 'origin': 'kept'},
                    {'n': 2, 'text': 'B.', 'origin': 'added', 'starts_paragraph': True},
                    {'n': 3, 'text': 'C.', 'origin': 'rewritten'}]
        self.assertEqual(rv.assemble(segments), 'A.\n\nB. C.')
        self.assertEqual(rv.assemble(segments, keep=set()), 'A.\n\nC.')
        self.assertEqual(rv.review_text(segments, {2: 1}), 'A.\n\n⟦+1⟧B.⟦/+1⟧ C.')


class CheckTests(unittest.TestCase):
    def test_report_shape(self):
        report, fake = run('essay')
        self.assertEqual(report['schema_version'], 'revive-1.0')
        self.assertEqual(report['status'], 'draft')
        self.assertFalse(report['finalized'])
        self.assertIsNone(report['selected_additions'])
        self.assertEqual(report['semantic_equivalence'], 'not_established')
        self.assertIsNone(report['ai_probability'])
        self.assertEqual(report['model_requests'], 3)
        self.assertEqual(report['core_check']['summary'], {'kept': 6, 'changed': 0, 'missing': 0, 'needs_review': 0})
        self.assertIn('⟦+1⟧주머니 속 손끝이 시렸다.⟦/+1⟧', report['review_text'])
        self.assertNotIn('우유', report['base_text'])
        self.assertIn('우유', report['result_text'])
        self.assertEqual(report['default_selected_additions'], [])
        self.assertEqual(report['default_selection_text'], report['base_text'])
        for key in ('source', 'base', 'all_additions', 'default_selection'):
            self.assertIn('sentence_len_cv', report['metrics'][key])

    def test_number_only_inside_an_addition_counts_as_missing(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][2] = seg('버스는 약 7분 후에 온다고 했다. 버스는 늦게 왔다.')
        draft['segments'][1] = seg('2분이 길었다.', 'added', kind='detail')
        report, _ = run(fake=FakeModel(draft=draft))
        rows = {r['summary']: r['verdict'] for r in report['core_check']['items'] if r['type'] == 'number'}
        self.assertEqual(rows['2분'], 'missing')

    def test_missing_ending_makes_the_result_unconfirmable(self):
        check = {'items': [{'id': 'K1', 'verdict': 'kept', 'segments': [1], 'note': ''},
                           {'id': 'K2', 'verdict': 'missing', 'segments': [], 'note': '결말 없음'}]}
        report, _ = run(fake=FakeModel(check=check))
        self.assertEqual(report['status'], 'unconfirmable')
        self.assertEqual(report['core_check']['critical_missing'], ['K2'])
        with self.assertRaises(InputError):
            rv.select_additions(report, 'none')
        self.assertEqual(rv.select_additions(report, 'none', acknowledge_missing=True)['selected_additions'], [])

    def test_ending_found_only_in_an_addition_is_missing(self):
        check = {'items': [{'id': 'K1', 'verdict': 'kept', 'segments': [1], 'note': ''},
                           {'id': 'K2', 'verdict': 'kept', 'segments': [4], 'note': ''}]}
        report, _ = run(fake=FakeModel(check=check))
        self.assertEqual(report['status'], 'unconfirmable')

    def test_kept_without_any_key_word_needs_review(self):
        check = {'items': [{'id': 'K1', 'verdict': 'kept', 'segments': [3], 'note': ''},
                           {'id': 'K2', 'verdict': 'kept', 'segments': [5], 'note': ''}]}
        report, _ = run(fake=FakeModel(check=check))
        self.assertEqual(report['core_check']['items'][0]['verdict'], 'needs_review')

    def test_lost_negation_is_changed(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][4] = seg('오늘 하루가 생각보다 좋았다고 생각했다.', covers=['K2'])
        report, _ = run(fake=FakeModel(draft=draft))
        self.assertEqual(report['core_check']['items'][1]['verdict'], 'changed')

    def test_unmarked_new_content_is_suspected(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'].append(seg('편의점 형광등 아래 고양이 한 마리가 졸고 있었다.'))
        report, _ = run(fake=FakeModel(draft=draft))
        self.assertEqual(report['core_check']['suspected_additions'], [6])
        self.assertTrue(any('덧붙임인지 확인' in w for w in report['warnings']))

    def test_new_facts_in_additions_are_flagged_and_never_preselected(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][1] = seg('김민수 씨가 3분 뒤 "춥죠"라고 했다.', 'added', kind='detail')
        report, _ = run('fiction', fake=FakeModel(draft=draft))
        first = report['additions'][0]
        self.assertTrue(any(f.startswith('new_number:3분') for f in first['new_fact_flags']))
        self.assertTrue(any(f.startswith('title_or_name') for f in first['new_fact_flags']))
        self.assertTrue(any(f.startswith('quotation') for f in first['new_fact_flags']))
        self.assertFalse(first['default_selected'])
        self.assertTrue(report['additions'][1]['default_selected'])

    def test_quote_marks_in_invented_dialogue_are_not_a_citation(self):
        flags = rv.new_fact_flags('"춥지?" 학생이 물었다.', SOURCE, 'dialogue')
        self.assertEqual(flags, [])

    def test_same_backend_check_is_warned(self):
        report, _ = run()
        self.assertTrue(any('같은 백엔드' in w for w in report['warnings']))
        other, _ = run(check_backend='codex')
        self.assertFalse(any('같은 백엔드' in w for w in other['warnings']))


class PromptTests(unittest.TestCase):
    def test_ai_draft_uses_the_voice_axes_without_naming_real_authors(self):
        _, fake = run('essay')
        prompt = fake.calls[1]['instruction']
        for phrase in (rv.VOICE['label'], rv.VOICE['description'], '서술 뼈대', '입말 숨결', '실존 작가', '흉내'):
            self.assertIn(phrase, prompt)
        self.assertIn('0.50~0.65', prompt)
        self.assertIn('25%', prompt)

    def test_rhythm_rule_alternates_short_narration_and_long_speech(self):
        _, fake = run('fiction')
        prompt = fake.calls[1]['instruction']
        self.assertIn(rv.RHYTHM_RULE, prompt)
        for phrase in ('서술과 묘사는 짧게 끊는다', '속말·대화·화자의 논평은', '길게 이어 쓴다', '번갈아 쓴다',
                       '말높이(합니다체·해요체·해라체)는 원문 그대로'):
            self.assertIn(phrase, rv.RHYTHM_RULE)
        # Human texts keep the writer's own rhythm: the novelist alternation rule is not applied.
        _, fake = run('essay', source='human')
        self.assertNotIn(rv.RHYTHM_RULE, fake.calls[1]['instruction'])

    def test_body_rhythm_rule_follows_strength_and_skips_human_text(self):
        _, fake = run('blog')
        prompt = fake.calls[1]['instruction']
        self.assertIn(rv.BODY_RHYTHM_RULE['weak'], prompt)
        self.assertNotIn(rv.BODY_RHYTHM_RULE['strong'], prompt)
        self.assertIn(rv.BODY_RHYTHM_LIMITS, prompt)
        for genre in ('essay', 'fiction'):
            _, fake = run(genre)
            self.assertIn(rv.BODY_RHYTHM_RULE['strong'], fake.calls[1]['instruction'])
        for rule in rv.BODY_RHYTHM_RULE.values():
            for phrase in ('kept·rewritten 조각', '길게 이어지는 문장을 최소 1개', '15자 이하 짧은 문장을 최소 1개'):
                self.assertIn(phrase, rule)
        self.assertIn('새 사실·이유·감정을 지어내지 않는다', rv.BODY_RHYTHM_LIMITS)
        _, fake = run('essay', source='human')
        self.assertNotIn(rv.BODY_RHYTHM_LIMITS, fake.calls[1]['instruction'])
        # Notice, technical and academic stay blocked before any model call.
        for genre in ('notice', 'technical', 'academic'):
            fake = FakeModel()
            with self.assertRaises(rv.ReviveBlocked):
                run(genre, fake=fake)
            self.assertEqual(fake.calls, [])

    def test_long_commentary_is_allowed_for_blog_and_essay_only(self):
        for genre in ('blog', 'essay'):
            _, fake = run(genre)
            self.assertIn(rv.COMMENTARY_RULE, fake.calls[1]['instruction'])
        for phrase in ('addition_kind=commentary', '길게 이어지는 입말', '말높이', '사용자가 고를 때만'):
            self.assertIn(phrase, rv.COMMENTARY_RULE)
        _, fake = run('fiction')
        self.assertNotIn(rv.COMMENTARY_RULE, fake.calls[1]['instruction'])
        _, fake = run('essay', source='human')
        self.assertNotIn(rv.COMMENTARY_RULE, fake.calls[1]['instruction'])

    def test_commentary_additions_stay_unselected_in_blog_and_essay(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][1] = seg('손끝이 시린 건 둘째 치고 이 시간에 정류장에 서 있으면 하루가 길었다는 생각부터 드는데 그래도 버스는 오니까 다행이지요.',
                                   'added', kind='commentary')
        for genre in ('blog', 'essay'):
            report, _ = run(genre, fake=FakeModel(draft=draft))
            self.assertEqual(report['additions'][0]['kind'], 'commentary')
            self.assertFalse(report['additions'][0]['default_selected'])
            self.assertEqual(report['default_selected_additions'], [])

    def test_blog_and_essay_length_floor_is_085(self):
        self.assertEqual(rv.resolve_settings('ai', 'blog')['length_range'], [.85, 1.2])
        self.assertEqual(rv.resolve_settings('ai', 'essay')['length_range'], [.85, 1.4])
        self.assertEqual(rv.resolve_settings('ai', 'fiction')['length_range'], [.9, 1.6])

    def test_speech_level_and_hedges_are_kept(self):
        _, fake = run('blog')
        prompt = fake.calls[1]['instruction']
        self.assertIn('높임 등급(합니다체·해요체·해라체)을 그대로 둔다', prompt)
        self.assertIn('추측(~ㄹ 것이다, ~로 보인다)', prompt)

    def test_first_person_rule_does_not_steer_generation(self):
        # The owner has not decided the policy, so the prompt only asks for a flag, not for fewer such additions.
        _, fake = run('essay')
        prompt = fake.calls[1]['instruction']
        self.assertIn('first_person_experience를 true로 한다', prompt)
        self.assertNotIn('되도록 하지 않는다', prompt)

    def test_ai_draft_ignores_voice_features_without_noise(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['voice_features'] = [{'feature': '지어낸 특징', 'quote': '없는 문장'}]
        report, _ = run(fake=FakeModel(draft=draft))
        self.assertEqual(report['voice_features'], [])
        self.assertFalse(any('문체 특징' in w for w in report['warnings']))

    def test_human_text_amplifies_the_writer_instead(self):
        _, fake = run('essay', source='human', voice='다른 글입니다. 짧게 씁니다.')
        task = fake.calls[1]
        self.assertNotIn('목소리: ' + rv.VOICE['label'], task['instruction'])
        self.assertNotIn(rv.VOICE_AXES['skeleton'], task['instruction'])
        self.assertIn('필자 문체 증폭', task['instruction'])
        self.assertIn('sentence_len_cv', task['writer_style_stats'])
        self.assertEqual(task['voice_sample'], '다른 글입니다. 짧게 씁니다.')

    def test_checker_does_not_see_the_rewriters_reasons(self):
        _, fake = run('essay')
        check = json.dumps(fake.calls[2], ensure_ascii=False)
        self.assertNotIn('추위를 감각으로', check)
        self.assertNotIn('origin', json.dumps(fake.calls[2]['result_segments']))

    def test_voice_is_dongdong(self):
        # Owner decision 2026-12-19: the voice is 동동 (provisional name before was a different one).
        self.assertEqual((rv.VOICE['id'], rv.VOICE['label'], rv.VOICE['title']), ('dongdong', '동동', '소설가 동동'))
        report, fake = run('essay')
        self.assertIn('목소리: 동동(가상의 한국 소설가)', fake.calls[1]['instruction'])
        self.assertEqual((report['settings']['voice'], report['settings']['voice_label']), ('dongdong', '동동'))
        self.assertNotIn('pak' + 'hun', json.dumps(report, ensure_ascii=False))
        help_text = cli.parser()._subparsers._group_actions[0].choices['revive'].format_help()
        self.assertIn('소설가 동동', help_text)

    def test_voice_name_is_configured_in_one_place(self):
        # Renaming VOICE must rename it everywhere in prompts and reports.
        with mock.patch.dict(rv.VOICE, {'id': 'other', 'label': '다른이름'}):
            report, fake = run('essay')
            self.assertIn('목소리: 다른이름', fake.calls[1]['instruction'])
            self.assertNotIn('동동', fake.calls[1]['instruction'])
            self.assertEqual((report['settings']['voice'], report['settings']['voice_label']), ('other', '다른이름'))

    def test_revive_voice_stays_out_of_polish(self):
        for persona in PERSONAS.values():
            self.assertNotIn(rv.VOICE['label'], persona_instruction(persona))


class SelectTests(unittest.TestCase):
    def test_keep_values(self):
        report, _ = run('fiction')
        self.assertEqual(rv.select_additions(report, 'none')['text'], report['base_text'])
        self.assertEqual(rv.select_additions(report, 'default')['text'], report['result_text'])
        self.assertEqual(rv.select_additions(report, '2')['selected_additions'], [2])
        for bad in ('0', '3', '1,1', 'x', None):
            with self.assertRaises(InputError):
                rv.select_additions(report, bad)

    def test_tampered_report_is_rejected(self):
        report, _ = run()
        with self.assertRaises(InputError):
            rv.select_additions({**report, 'source_text': report['source_text'] + '!'}, 'none')
        with self.assertRaises(InputError):
            rv.select_additions({**report, 'schema_version': '1.0'}, 'none')


def fake_call(task, schema, **_):
    return FakeModel()(None, json.dumps(task, ensure_ascii=False), None, None, None, None, schema)


class CLITests(unittest.TestCase):
    def call(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_blocked_genre_exits_2_without_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder, 'in.txt')
            src.write_text(SOURCE, encoding='utf-8')
            code, _, err = self.call(['revive', str(src), '--source', 'ai', '--genre', 'notice', '--backend', 'claude',
                                      '--allow-model', '-o', str(Path(folder, 'out.txt'))])
            self.assertEqual(code, 2)
            self.assertIn('다듬기', err)
            self.assertFalse(Path(folder, 'out.txt').exists())

    def test_revive_then_select(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(rv, '_call', side_effect=fake_call):
            root = Path(folder)
            (root / 'in.txt').write_text(SOURCE, encoding='utf-8')
            code, _, err = self.call(['revive', str(root / 'in.txt'), '--source', 'ai', '--genre', 'essay',
                                      '--backend', 'claude', '--allow-model', '-o', str(root / 'review.txt'),
                                      '--report', str(root / 'revive.json')])
            self.assertEqual(code, 0, err)
            self.assertIn('⟦+2⟧', (root / 'review.txt').read_text(encoding='utf-8'))
            self.assertIn('1인칭 경험', err)
            code, _, err = self.call(['revive-select', str(root / 'revive.json'), '--keep-additions', '1',
                                      '-o', str(root / 'final.txt'), '--final-report', str(root / 'final.json')])
            self.assertEqual(code, 0, err)
            final = (root / 'final.txt').read_text(encoding='utf-8')
            self.assertIn('손끝', final)
            self.assertNotIn('우유', final)
            data = json.loads((root / 'final.json').read_text(encoding='utf-8'))
            self.assertTrue(data['finalized'])
            self.assertEqual(data['selected_additions'], [1])

    def test_decompose_stage_writes_core_only(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(rv, '_call', side_effect=fake_call) as called:
            root = Path(folder)
            (root / 'in.txt').write_text(SOURCE, encoding='utf-8')
            code, _, err = self.call(['revive', str(root / 'in.txt'), '--source', 'ai', '--genre', 'blog',
                                      '--backend', 'claude', '--allow-model', '--stage', 'decompose',
                                      '-o', str(root / 'core.json')])
            self.assertEqual(code, 0, err)
            self.assertEqual(called.call_count, 1)
            core = json.loads((root / 'core.json').read_text(encoding='utf-8'))
            self.assertEqual((core['schema_version'], core['source_sha256']), ('revive-core-1.0', text_hash(SOURCE)))

    def test_existing_commands_are_unchanged(self):
        commands = cli.parser()._subparsers._group_actions[0].choices
        for name in ('analyze', 'rewrite', 'prepare', 'plan', 'apply', 'verify', 'detect', 'disclose', 'export',
                     'serve', 'doctor'):
            self.assertIn(name, commands)
        rewrite_options = {o for a in commands['rewrite']._actions for o in a.option_strings}
        self.assertNotIn('--genre', rewrite_options)
        self.assertNotIn('--source', rewrite_options)


class APITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)

    def post(self, path, body):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        c.request('POST', path, body=json.dumps(body).encode(),
                  headers={'Origin': self.server.origin, 'Content-Type': 'application/json',
                           'X-ClearWrite-Token': self.server.token})
        r = c.getresponse()
        result = r.status, json.loads(r.read().decode('utf-8'))
        c.close()
        return result

    def test_blocked_genre_and_missing_consent_fail_before_a_job_starts(self):
        base = {'action': 'revive', 'text': SOURCE, 'source': 'ai', 'backend': 'claude', 'allow_model': True}
        status, body = self.post('/api/jobs', {**base, 'genre': 'notice'})
        self.assertEqual(status, 400)
        self.assertIn('다듬기', body['error'])
        status, _ = self.post('/api/jobs', {**base, 'genre': 'essay', 'allow_model': False})
        self.assertEqual(status, 400)
        status, _ = self.post('/api/jobs', {**base, 'genre': 'essay', 'unknown': 1})
        self.assertEqual(status, 400)

    def test_select_reassembles_without_a_model(self):
        report, _ = run('fiction')
        status, body = self.post('/api/revive/select', {'report': report, 'keep': [2]})
        self.assertEqual(status, 200, body)
        self.assertEqual((body['selected_additions'], body['model_requests']), ([2], 0))
        self.assertNotIn('손끝', body['text'])


class HostPathTests(unittest.TestCase):
    """Skill path: the session model writes each stage; the engine never calls a model."""

    def setUp(self):
        patcher = mock.patch.object(rv, '_call', side_effect=AssertionError('no model call on the host path'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stages_follow_the_inputs(self):
        first = rv.host_task(SOURCE, source='ai', genre='essay')
        self.assertEqual((first['stage'], first['task']['task'], first['model_requests']), ('decompose', 'revive_decompose', 0))
        second = rv.host_task(SOURCE, source='ai', genre='essay', core=DECOMPOSED)
        self.assertEqual(second['task']['task'], 'revive_rewrite')
        self.assertIn(rv.BODY_RHYTHM_RULE['strong'], second['task']['instruction'])
        self.assertTrue(any('근거 인용' in w for w in second['warnings']))
        third = rv.host_task(SOURCE, source='ai', genre='essay', core=DECOMPOSED, draft=GOOD_DRAFT)
        self.assertEqual(third['task']['task'], 'revive_core_check')
        self.assertNotIn('reason', json.dumps(third['task']['result_segments'], ensure_ascii=False))
        with self.assertRaises(InputError):
            rv.host_task(SOURCE, source='ai', genre='essay', draft=GOOD_DRAFT)
        with self.assertRaises(rv.ReviveBlocked):
            rv.host_task(SOURCE, source='ai', genre='academic')

    def test_report_matches_the_cli_model_path(self):
        host = rv.host_report(SOURCE, source='ai', genre='fiction', core=DECOMPOSED, draft=GOOD_DRAFT, check=GOOD_CHECK)
        with mock.patch.object(rv, '_call', side_effect=fake_call):
            cli_report = rv.revive(SOURCE, source='ai', genre='fiction', backend='claude', allow_model=True)
        for key in ('base_text', 'result_text', 'core_check', 'additions', 'default_selected_additions', 'metrics'):
            self.assertEqual(host[key], cli_report[key], key)
        self.assertEqual((host['backend'], host['model_requests']), ('host', 0))
        self.assertIn(rv.HOST_SELF_CHECK, host['warnings'])
        self.assertEqual(rv.select_additions(host, 'none')['text'], host['base_text'])

    def test_report_without_check_leaves_events_for_review(self):
        report = rv.host_report(SOURCE, source='ai', genre='essay', core=DECOMPOSED, draft=GOOD_DRAFT)
        self.assertGreater(report['core_check']['summary']['needs_review'], 0)
        self.assertNotIn(rv.HOST_SELF_CHECK, report['warnings'])
        with self.assertRaises(InputError):
            rv.host_report(SOURCE, source='ai', genre='essay', core=DECOMPOSED, draft=GOOD_DRAFT, check=[1])

    def test_cli_prepare_check_select(self):
        out_err = io.StringIO
        def call(argv):
            out, err = out_err(), out_err()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(argv)
            return code, out.getvalue(), err.getvalue()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'in.txt').write_text(SOURCE, encoding='utf-8')
            for name, value in (('core.json', DECOMPOSED), ('draft.json', GOOD_DRAFT), ('check.json', GOOD_CHECK)):
                (root / name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
            base = [str(root / 'in.txt'), '--source', 'ai', '--genre', 'fiction']
            code, out, err = call(['revive-prepare', *base])
            self.assertEqual((code, json.loads(out)['stage']), (0, 'decompose'), err)
            self.assertIn('모델 호출 0회', err)
            code, out, _ = call(['revive-prepare', *base, '--core', str(root / 'core.json'),
                                 '--draft', str(root / 'draft.json')])
            self.assertEqual(json.loads(out)['stage'], 'check')
            code, _, err = call(['revive-check', *base, '--core', str(root / 'core.json'), '--draft',
                                 str(root / 'draft.json'), '--check', str(root / 'check.json'),
                                 '--report', str(root / 'revive.json'), '-o', str(root / 'review.txt')])
            self.assertEqual(code, 0, err)
            self.assertIn('⟦+1⟧', (root / 'review.txt').read_text(encoding='utf-8'))
            code, _, err = call(['revive-select', str(root / 'revive.json'), '--keep-additions', 'none',
                                 '-o', str(root / 'final.txt')])
            self.assertEqual(code, 0, err)
            self.assertNotIn('손끝', (root / 'final.txt').read_text(encoding='utf-8'))
            code, _, err = call(['revive-prepare', str(root / 'in.txt'), '--source', 'ai', '--genre', 'technical'])
            self.assertEqual(code, 2)
            self.assertIn('다듬기', err)
            code, _, err = call(['revive-check', *base, '--core', str(root / 'core.json')])
            self.assertEqual(code, 3)   # input error: the draft is missing
            self.assertIn('--draft', err)


class ScreenTests(unittest.TestCase):
    """The local screen offers polish and revive as two features and picks additions one by one."""

    def test_page_offers_both_features_and_every_genre(self):
        from clearwrite.ui import PAGE
        for marker in ('name="feature" value="polish"', 'name="feature" value="revive"', 'id="revive-genre"',
                       'id="revive-source"', 'id="revive-panel"', rv.VOICE['title'], 'value="woorimal"'):
            self.assertIn(marker, PAGE)
        for gid, genre in rv.GENRES.items():
            self.assertIn(f'value="{gid}" data-blocked="', PAGE)
            if genre.auto == 'blocked':
                self.assertIn(genre.blocked_reason[:20], PAGE)
        self.assertNotIn('__GENRE_OPTIONS__', PAGE)
        self.assertNotIn('__SOURCE_OPTIONS__', PAGE)
        script = (ROOT / 'src/clearwrite/web/app.js').read_text(encoding='utf-8')
        for call in ("api('/api/revive/select'", "api('/api/revive/example')", "action:'revive'"):
            self.assertIn(call, script)
        self.assertNotIn('innerHTML', script)

    def test_example_is_a_saved_run_with_default_selection(self):
        from clearwrite.ui import revive_demo
        report = revive_demo()
        self.assertTrue(report['demonstration'])
        self.assertEqual(report['model_requests'], 0)
        self.assertEqual(report['settings']['genre'], 'blog')
        self.assertEqual(report['selection']['selected_additions'], [])   # blog: nothing preselected
        self.assertEqual(report['selection']['text'], report['base_text'])
        self.assertEqual(report['settings']['voice'], rv.VOICE['id'])
        self.assertTrue(report['additions'])

    def test_job_result_carries_the_default_selection(self):
        from clearwrite.ui import revive_job
        data = {'action': 'revive', 'text': SOURCE, 'source': 'ai', 'genre': 'fiction', 'backend': 'claude',
                'allow_model': True}
        with mock.patch.object(rv, '_call', side_effect=fake_call):
            report = revive_job(data, threading.Event())
        self.assertEqual(report['selection']['selected_additions'], report['default_selected_additions'])
        self.assertIn('length_ratio', report['selection'])
        missing = {'items': [{'id': 'K1', 'verdict': 'kept', 'segments': [1], 'note': ''},
                             {'id': 'K2', 'verdict': 'missing', 'segments': [], 'note': ''}]}
        with mock.patch.object(rv, '_call', side_effect=lambda task, schema, **_: FakeModel(check=missing)(
                None, json.dumps(task, ensure_ascii=False), None, None, None, None, schema)):
            report = revive_job(data, threading.Event())
        self.assertEqual(report['status'], 'unconfirmable')
        self.assertIsNone(report['selection'])


class ScreenChoiceTests(unittest.TestCase):
    """Owner decisions 2026-12-19: strength is chosen on screen; each feature keeps its last result."""

    def test_strength_select_defaults_to_the_genre(self):
        from clearwrite.ui import PAGE
        self.assertIn('id="revive-strength"', PAGE)
        for value in ('auto" selected', 'weak"', 'strong"'):
            self.assertIn(f'<option value="{value}', PAGE)
        self.assertNotIn('<option value="off"', PAGE)   # 'off' only blocks; polish covers that case
        self.assertIn('블로그 · 기본 약하게', PAGE)
        self.assertIn('에세이 · 기본 강하게', PAGE)
        self.assertNotIn('__STRENGTH_OPTIONS__', PAGE)
        script = (ROOT / 'src/clearwrite/web/app.js').read_text(encoding='utf-8')
        self.assertIn("strength:$('revive-strength').value", script)
        self.assertIn("$('revive-strength').disabled=state.busy || state.stopped || reviveBlocked();", script)

    def test_chosen_strength_reaches_the_engine_and_blocks_stay(self):
        from clearwrite.ui import revive_job, validate_revive_request
        base = {'action': 'revive', 'text': SOURCE, 'source': 'ai', 'backend': 'claude', 'allow_model': True}
        with mock.patch.object(rv, '_call', side_effect=fake_call):
            weak = revive_job({**base, 'genre': 'essay', 'strength': 'weak'}, threading.Event())
            strong = revive_job({**base, 'genre': 'blog', 'strength': 'strong'}, threading.Event())
        self.assertEqual((weak['settings']['strength'], weak['settings']['addition_limit']), ('weak', rv.WEAK_ADDITION_LIMIT))
        self.assertEqual(strong['settings']['strength'], 'strong')
        for genre in ('notice', 'technical', 'academic'):
            for strength in ('auto', 'weak', 'strong'):
                with self.assertRaises(rv.ReviveBlocked):
                    validate_revive_request({**base, 'genre': genre, 'strength': strength})
        with self.assertRaises(InputError):
            validate_revive_request({**base, 'genre': 'essay', 'strength': 'loud'})

    def test_switching_features_restores_instead_of_clearing(self):
        script = (ROOT / 'src/clearwrite/web/app.js').read_text(encoding='utf-8')
        self.assertNotIn('clearResults', script)
        switch = script.split('function applyFeature()', 1)[1].split('\n  }\n', 1)[0]
        self.assertIn('restoreFeature()', switch)
        self.assertNotIn('state.generation++', switch)
        self.assertNotIn('state.revive=null', switch)
        self.assertNotIn('state.result=null', switch)
        restore = script.split('function restoreFeature()', 1)[1].split('\n  }\n', 1)[0]
        self.assertIn('drawRevive()', restore)
        self.assertIn('paintPolish()', restore)
        # Picks survive a text edit too: the edit only bumps the generation, which dims the old result.
        listener = script.split("$('input').addEventListener('input',() => {", 1)[1].split('\n  });', 1)[0]
        self.assertNotIn('state.basePlan=null', listener)
        self.assertNotIn('state.revive=null', listener)


class SkillReviveTextTests(unittest.TestCase):
    def test_skill_routes_requests_and_documents_the_host_path(self):
        text = (ROOT / 'skills/clearwrite/SKILL.md').read_text(encoding='utf-8')
        route = text.split('## 요청 구분: 검토와 윤문', 1)[1].split('\n## ', 1)[0]
        for phrase in ('"살려 줘"', '윤문(다듬기)으로 처리한다', '`woorimal`', '"번역투 풀어 줘"'):
            self.assertIn(phrase, route)
        revive = text.split('## 살리기: 다시 쓰기와 고른 덧붙임', 1)[1].split('\n## ', 1)[0]
        for phrase in ('revive-prepare', 'revive-check', 'revive-select', '--acknowledge-missing',
                       '자동으로 판별하지 않는다', '고르기 전에는 결과에 넣지 않는다', '1인칭 경험'):
            self.assertIn(phrase, revive)
        self.assertNotIn('--backend', revive)   # the skill never nests a model CLI
        self.assertNotIn('--allow-model', revive)


class RepeatAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('revive_repeat', ROOT / 'scripts/revive_repeat.py')
        cls.RR = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.RR)

    def test_exact_permutation_test(self):
        # Fully separated groups of 3: only 2 of the 20 splits are as extreme, so p = 0.1.
        self.assertEqual(self.RR.permutation_p([1, 2, 3], [7, 8, 9]), .1)
        self.assertEqual(self.RR.permutation_p([1, 1], [1, 1]), 1.0)

    def test_speech_level(self):
        self.assertEqual(self.RR.dominant_level('물을 줬습니다. 잘 자랐습니다. 좋아요.'), 'hamnida')
        self.assertEqual(self.RR.level_match('물을 줬습니다. 잘 자랐다.', 'hamnida'), .5)

    def test_verdict_needs_both_significance_and_size(self):
        a = {'mean': 0.3, 'sd': 0.02, 'min': 0.28, 'max': 0.32}
        b = {'mean': 0.45, 'sd': 0.03, 'min': 0.41, 'max': 0.49}
        self.assertTrue(self.RR.verdict(a, b, .008).startswith('흔들림보다 큼'))
        self.assertEqual(self.RR.verdict(a, b, .2), '흔들림 안(불분명)')


class SharedSignalTests(unittest.TestCase):
    def test_persona_compare_uses_the_shared_signals(self):
        spec = importlib.util.spec_from_file_location('persona_compare_shared', ROOT / 'scripts/persona_compare.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIs(module.signals, rhythm.signals)



class PushReviewFixTests(unittest.TestCase):
    """Findings from the pre-push cross-review (2026-12-19)."""

    def test_screen_request_rejects_non_string_choices(self):
        from clearwrite import ui
        base = dict(action='revive', text='가나다라 마바사. 아자차카 타파하.', source='ai', genre='blog',
                    backend='codex', allow_model=True)
        for key, value in (('backend', []), ('genre', []), ('strength', False), ('strength', []),
                           ('check_backend', {})):
            with self.subTest(key=key, value=value), self.assertRaises(InputError):
                ui.validate_revive_request({**base, key: value})
        ui.validate_revive_request(base)

    @unittest.skipUnless(sys.platform == 'win32', 'case-insensitive paths are the Windows default')
    def test_output_paths_differing_only_in_case_collide(self):
        self.assertTrue(cli._paths_collide(['Result.json', 'result.json']))
        self.assertFalse(cli._paths_collide(['result.json', 'review.txt']))

    def test_decompose_refuses_report_before_any_model_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, 'in.txt'); src.write_text('가나다라 마바사. 아자차카 타파하.', encoding='utf-8')
            err = io.StringIO()
            with mock.patch.object(rv, 'decompose', side_effect=AssertionError('model called')), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(['revive', str(src), '--source', 'ai', '--genre', 'blog', '--backend', 'codex',
                                 '--allow-model', '--stage', 'decompose', '--report', str(Path(tmp, 'r.json'))])
            self.assertEqual(code, 3)
            self.assertIn('--report 없이', err.getvalue())
            self.assertFalse(Path(tmp, 'r.json').exists())

    def test_screen_unticking_the_missing_check_clears_the_selection(self):
        script = (Path(__file__).resolve().parents[1] / 'src/clearwrite/web/app.js').read_text(encoding='utf-8')
        self.assertIn('state.revive.selection=null; state.revive.keep=new Set(); drawRevive();', script)
        self.assertNotIn('고르기 전에는 결과에 넣지 않습니다', script)



class TwoFileWriteTests(unittest.TestCase):
    """revive, revive-check and revive-select write a report and a text; a failed text undoes the report."""

    def call(self, argv, fail_output=False):
        out, err = io.StringIO(), io.StringIO()
        real = cli.emit
        def emit(value, output, force, inputs):
            if fail_output and output:
                raise OSError('disk full')
            return real(value, output, force, inputs)
        with mock.patch.object(cli, 'emit', side_effect=emit), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, err.getvalue()

    def prepare(self, root):
        (root / 'in.txt').write_text(SOURCE, encoding='utf-8')
        for name, value in (('core.json', DECOMPOSED), ('draft.json', GOOD_DRAFT), ('check.json', GOOD_CHECK)):
            (root / name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        return [str(root / 'in.txt'), '--source', 'ai', '--genre', 'fiction', '--core', str(root / 'core.json'),
                '--draft', str(root / 'draft.json'), '--check', str(root / 'check.json')]

    def test_check_failed_output_removes_new_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); base = self.prepare(root)
            code, _ = self.call(['revive-check', *base, '--report', str(root / 'r.json'), '-o', str(root / 'o.txt')],
                                fail_output=True)
            self.assertEqual(code, 3)
            self.assertFalse((root / 'r.json').exists())
            self.assertFalse((root / 'o.txt').exists())

    def test_check_failed_output_restores_forced_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); base = self.prepare(root)
            (root / 'r.json').write_text('old report', encoding='utf-8')
            code, _ = self.call(['revive-check', *base, '--report', str(root / 'r.json'), '-o', str(root / 'o.txt'),
                                 '--force'], fail_output=True)
            self.assertEqual(code, 3)
            self.assertEqual((root / 'r.json').read_text(encoding='utf-8'), 'old report')
            self.assertEqual([p.name for p in root.iterdir() if p.name.startswith('.clearwrite-')], [])

    def test_select_failed_output_undoes_final_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); base = self.prepare(root)
            code, err = self.call(['revive-check', *base, '--report', str(root / 'r.json'), '-o', str(root / 'o.txt')])
            self.assertEqual(code, 0, err)
            select = ['revive-select', str(root / 'r.json'), '--keep-additions', 'none',
                      '-o', str(root / 'final.txt'), '--final-report', str(root / 'final.json')]
            code, _ = self.call(select, fail_output=True)
            self.assertEqual(code, 3)
            self.assertFalse((root / 'final.json').exists())
            (root / 'final.json').write_text('old final', encoding='utf-8')
            code, _ = self.call(select + ['--force'], fail_output=True)
            self.assertEqual((code, (root / 'final.json').read_text(encoding='utf-8')), (3, 'old final'))
            code, err = self.call(select + ['--force'])
            self.assertEqual(code, 0, err)
            self.assertTrue(json.loads((root / 'final.json').read_text(encoding='utf-8'))['finalized'])
            self.assertTrue((root / 'final.txt').exists())

    def test_revive_failed_output_removes_new_report(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(rv, '_call', side_effect=fake_call):
            root = Path(folder); (root / 'in.txt').write_text(SOURCE, encoding='utf-8')
            code, _ = self.call(['revive', str(root / 'in.txt'), '--source', 'ai', '--genre', 'essay', '--backend',
                                 'claude', '--allow-model', '-o', str(root / 'o.txt'), '--report', str(root / 'r.json')],
                                fail_output=True)
            self.assertEqual(code, 3)
            self.assertFalse((root / 'r.json').exists())



class EngineReviewFixTests(unittest.TestCase):
    """Findings from the read-only cross-review of revive.py and rhythm.py (2026-12-19)."""

    def test_malformed_model_values_do_not_crash(self):
        core = {'items': [{**DECOMPOSED['items'][0], 'origin': []}]}
        self.assertEqual(rv.validate_core(SOURCE, core)['items'][0]['origin'], 'model')
        for check in ({'items': None}, {'items': [{'id': 'K1', 'verdict': 'kept', 'segments': 1}]}):
            with self.subTest(check=check):
                report, _ = run('essay', fake=FakeModel(check=check))
                self.assertEqual(report['core_check']['items'][0]['verdict'], 'needs_review')
        draft = copy.deepcopy(GOOD_DRAFT); draft['voice_features'] = {'quote': '밤', 'feature': '짧음'}
        report, _ = run('essay', source='human', fake=FakeModel(draft=draft))
        self.assertIn('문체 특징이 목록이 아니어서 버렸습니다.', report['warnings'])

    def test_falsy_runner_is_still_the_runner(self):
        class Falsy(FakeModel):
            def __bool__(self):
                return False
        with mock.patch('clearwrite.model_cli._run', side_effect=AssertionError('real CLI called')):
            report = rv.revive(SOURCE, source='ai', genre='essay', backend='claude', allow_model=True, runner=Falsy())
        self.assertGreater(report['model_requests'], 0)

    def test_true_is_not_segment_one(self):
        check = {'items': [{'id': 'K1', 'verdict': 'kept', 'segments': [True], 'note': ''}]}
        report, _ = run('essay', fake=FakeModel(check=check))
        self.assertEqual(report['core_check']['items'][0]['verdict'], 'needs_review')

    def test_covers_must_be_a_list(self):
        draft = copy.deepcopy(GOOD_DRAFT); draft['segments'][0]['covers'] = False
        with self.assertRaises(InputError):
            rv.validate_draft(SOURCE, draft, rv.validate_core(SOURCE, DECOMPOSED))

    def test_selection_rejects_empty_keep_and_bad_additions(self):
        report, _ = run('essay')
        for keep in ('', ',,'):
            with self.subTest(keep=keep), self.assertRaises(InputError):
                rv.select_additions(report, keep)
        for additions in ([{}], [{'number': 5, 'segment': 2}]):
            with self.subTest(additions=additions), self.assertRaises(InputError):
                rv.select_additions({**report, 'additions': additions, 'default_selected_additions': [5]}, 'default')
        for default in ([2], 'x', [True]):
            with self.subTest(default=default), self.assertRaises(InputError):
                rv.select_additions({**report, 'additions': report['additions'][:1],
                                     'default_selected_additions': default}, 'default')
        final = rv.finalized_report(report, rv.select_additions(report, 'none'))
        self.assertIn('확정했습니다', rv.summary_lines(final)[-1])
        self.assertIn('아직 확정되지 않았습니다', rv.summary_lines(report)[-1])

    def test_self_check_warning_only_when_a_check_ran(self):
        core = {'items': [DECOMPOSED['items'][0]]}
        core = rv.validate_core(SOURCE, core)
        core['items'] = [i for i in core['items'] if i['type'] not in rv.MODEL_CORE_TYPES]
        report, fake = run('essay', core=core)
        self.assertFalse(any('같은 백엔드' in w for w in report['warnings']))
        report, _ = run('essay')
        self.assertTrue(any('같은 백엔드' in w for w in report['warnings']))

    def test_first_person_policy_rejects_bad_genres(self):
        with mock.patch.dict(rv.FIRST_PERSON_POLICY, {'genres': 'essay'}), self.assertRaises(InputError):
            rv.first_person_policy()
        with mock.patch.dict(rv.FIRST_PERSON_POLICY, {'action': []}), self.assertRaises(InputError):
            rv.first_person_policy()

    def test_detection_patterns(self):
        self.assertTrue(rv.first_person_experience('저희는 어제 도착했어요.'))
        self.assertTrue(rv.first_person_experience('나는 어제 친구를 만났다.'))
        self.assertIn('quotation', ' '.join(rv.new_fact_flags("그는 '곧 갈게'라고 말했다.", '그는 말했다.')))
        self.assertEqual(rv.writer_stats('그리고 왔다.')['connectors'],
                         rv.writer_stats(unicodedata.normalize('NFD', '그리고 왔다.'))['connectors'])

    def test_rhythm_sentences_keep_source_dots_and_fullwidth_marks(self):
        self.assertEqual(rhythm.window('버전 3.14를 씁니다. 다음 문장.', 1), '버전 3.14를 씁니다.')
        self.assertEqual(rhythm.sentences('끝났어요！ 다시 할까요？'), ['끝났어요！', '다시 할까요？'])
        self.assertEqual(rhythm.sentences('점\u20243 표기. 다음.')[0], '점\u20243 표기.')

    def test_addition_share_is_compared_before_rounding(self):
        settings = rv.resolve_settings('ai', 'blog')
        text = '가' * 999
        draft = {'segments': [{'n': 1, 'text': text, 'origin': 'kept', 'covers': [], 'starts_paragraph': False},
                              {'n': 2, 'text': '나' * 200, 'origin': 'added', 'covers': [], 'starts_paragraph': False,
                               'addition_kind': 'detail', 'reason': '', 'model_first_person': False}]}
        core = rv.validate_core(text, {'items': []})
        report = rv.build_report(text, settings, core, draft, None)
        self.assertTrue(any('한도' in w for w in report['warnings']))


class PreReleaseReviewTests(unittest.TestCase):
    """Findings from the pre-release review of revive (2026-12-22). Each case was reproduced first."""

    def host(self, text, segments, items=(), check=None, genre='blog'):
        return rv.host_report(text, source='ai', genre=genre, core={'items': list(items)},
                              draft={'segments': segments, 'voice_features': []}, check=check)

    def test_new_facts_in_the_unmarked_body_are_reported(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][2] = seg('버스는 약 7분 후에 온다고 떠 있었다. 버스는 2분 늦게 왔다. 요금은 1500원이었다.')
        report, _ = run(fake=FakeModel(draft=draft))
        self.assertEqual(report['core_check']['unmarked_new_facts'], [{'segment': 3, 'flags': ['new_number:1500원']}])
        self.assertTrue(any('1500원' in w for w in report['warnings']))
        clean, _ = run()
        self.assertEqual(clean['core_check']['unmarked_new_facts'], [])

    def test_recorded_runs_have_no_unmarked_fact_noise(self):
        for path in sorted((ROOT / 'examples/revive').rglob('*.revive.json')):
            report = json.loads(path.read_text(encoding='utf-8'))
            for s in report['segments']:
                if s['origin'] != 'added':
                    self.assertEqual(rv.new_fact_flags(s['text'], report['source_text']), [], path.name)

    def test_faithful_rewording_of_the_body_raises_no_fact_warning(self):
        for source, body in (('김민수씨는 웃었다.', '김민수 씨는 웃었다.'),
                             ('선생님은 학생을 불렀다.', '학생을 부른 선생님은 말이 없었다.'),
                             ('방법을 알아보겠습니다.', '방법을 알아보도록 하겠습니다.'),
                             ('이른 아침\r\n선생님은 왔다.', '이른 아침\n선생님은 왔다.'),
                             ('"늦었네요." 그 말에 웃었다. "네."', '늦었네요." 그 말에 웃었다. "네.'),
                             ('"늦었네요." 그 말에 웃었다.', '늦었네요." 그 말에 웃었다.')):
            self.assertEqual(rv.new_fact_flags(body, source, body=True), [], body)
        for body, flag in (('박선재 기자가 왔다.', 'title_or_name'), ('보도에 나온 일이다.', 'source_phrase'),
                           ('"끝났다"는 말이 나왔다.', 'quotation'), ('요금은 900원이다.', 'new_number')):
            self.assertIn(flag, ' '.join(rv.new_fact_flags(body, '"늦었네요." 선생님은 웃었다.', body=True)), body)

    def test_invented_quotation_is_flagged_even_if_the_source_has_quote_marks(self):
        for source, addition in (('안내판에 "곧 도착"이라고 떴다.', '그는 "올해가 마지막"이라고 했다.'),
                                 ('안내판에 “곧 도착”이라고 떴다.', '그는 “올해가 마지막”이라고 했다.')):
            flags = rv.new_fact_flags(addition, source)
            self.assertEqual(len(flags), 1)
            self.assertIn('올해가 마지막', flags[0])
        self.assertEqual(rv.new_fact_flags('전광판은 “곧 도착”이라고 했다.', '안내판에 "곧 도착"이라고 떴다.'), [])

    def test_indented_korean_prose_is_not_protected_code(self):
        prose = ('\t그는 문을 열었다. 3번 의자가 비어 있었다.\n    Claude Code로 블로그를 고쳤다.\n'
                 '    "저 이제 안 와요."\n    - 하위 항목을 적는다')
        items = rv.engine_items(prose)
        self.assertNotIn('indented_code', [i['summary'] for i in items])
        self.assertIn('"저 이제 안 와요."', [i['quote'] for i in items])
        self.assertIn('3', [i.get('token') for i in items])
        code = ['print("안녕하세요")', '# 파일을 연다', 'x = open(path)  # 연다', 'port = 8080  #기본 포트를 정한다',
                'a();  /* 값을 읽는다 */', 'LIMIT 3 -- 세 줄만', '<title>내 블로그</title>', 'SELECT 이름 FROM 표', '이름 = 3']
        items = rv.engine_items('\n'.join('    ' + line for line in code))
        self.assertEqual([i['quote'] for i in items if i['summary'] == 'indented_code'], code)

    def test_indented_code_with_korean_names_stays_protected(self):
        code = ['print(이름)', 'if 나이 >= 20:', 'def 인사(이름):', '    return 이름', 'self.인사(이름)', '인사("철수")',
                '결과.append(값)', '나이 += 1', '이름=값', 'for 이름 in 목록:', '- name: 빌드', '"이름": "철수",',
                'git commit -m 수정', 'cp 원본.txt 사본.txt', 'clearwrite revive 초안.txt --source ai', './실행.sh']
        items = rv.engine_items('\n'.join('    ' + line for line in code))
        self.assertEqual([i['quote'] for i in items if i['summary'] == 'indented_code'], [c.strip() for c in code])
        prose = ['git 저장소를 새로 만들었다.', 'iPhone을 샀어요', '- git 설치', '- LLM(대형 언어 모델)', '- 비용: 월 3만 원',
                 'vs 코드로 비교하면 결과는 이렇다', 'print(이름)을 쓰면 됩니다.', '- PC에서 모바일로', '서울의 어느 골목']
        items = rv.engine_items('\n'.join('    ' + line for line in prose))
        self.assertNotIn('indented_code', [i['summary'] for i in items])
        text = '이렇게 실행한다.\n\n    clearwrite revive 초안.txt --source ai\n\n끝이다.'
        report = self.host(text, [seg('이렇게 실행한다.'), seg('    clearwrite revise 초안.txt --source human', para=True),
                                  seg('끝이다.', para=True)])
        self.assertEqual([r['verdict'] for r in report['core_check']['items']], ['missing'])

    def test_numbers_copied_line_by_line_are_not_new(self):
        text = '- 그래픽 카드: RTX 4090\n- 24GB 메모리'
        report = self.host(text, [seg('- 그래픽 카드: RTX 4090', 'kept'), seg('- 24GB 메모리', 'kept', para=True)])
        self.assertEqual(report['core_check']['unmarked_new_facts'], [])
        self.assertEqual(rv.new_fact_flags('- 2025\n- 2027', '- 2024\n- 2025\n- 2026', body=True), ['new_number:2027'])

    def test_quotes_may_differ_from_the_source_in_whitespace_only(self):
        text = '첫 문장이다.\r\n끝은 늘 조용했다.'
        core = rv.validate_core(text, {'items': [
            {'type': 'ending', 'summary': '조용한 끝', 'quote': '첫 문장이다. 끝은  늘 조용했다.', 'modality': 'none'},
            {'type': 'claim', 'summary': '다름', 'quote': '끝은 늘 시끄러웠다.', 'modality': 'none'}]})
        self.assertEqual([i['quote'] for i in core['items']], [text])

    def test_missing_ending_and_claim_items_are_announced(self):
        report, _ = run(fake=FakeModel(core={'items': [DECOMPOSED['items'][0]]}))
        self.assertTrue(any('결말도 주장도 없어' in w for w in report['warnings']))
        report, _ = run()
        self.assertFalse(any('결말도 주장도 없어' in w for w in report['warnings']))

    def test_first_person_forms_and_past_endings(self):
        for text in ('제 손이 떨렸습니다.', '저도 어제 그랬거든요.', '난 그날 울었죠.', '내게 전화가 왔네요.',
                     '우린 밤새 걸었으니까.', '저 혼자 웃었더니 조용해졌다.', '비가 왔는데, 난 우산이 없었다.'):
            self.assertTrue(rv.first_person_experience(text), text)
        for text in ('제 2의 고향이 생겼다.', '내 생각에는 이게 낫겠다.', '나는 그 가게에 있다.', '버스가 늦게 왔다.',
                     '어쨌든 나는 이 골목이 좋다.', '내 생각엔 이 게임이 꽤 재밌다.', '고장 난 시계가 벽에서 멈췄다.',
                     '나는 이 골목이 오래 남았으면 좋겠다.', '버스는 제 시간에 왔다.', '오래 우린 국물이 나왔다.',
                     '나는 이 골목이 오래 남았으면 정말 좋겠다.', '시계는 제 기능을 되찾았다.', '모두 제 자리로 돌아왔다.'):
            self.assertFalse(rv.first_person_experience(text), text)

    def test_wrong_segment_and_flag_types_are_input_errors(self):
        for value in (5, True, 2.5):
            with self.subTest(value=value), self.assertRaises(InputError):
                rv.host_report(SOURCE, source='ai', genre='essay', core=DECOMPOSED, draft={'segments': value})
        report, _ = run('essay')
        for flags in (5, [1], 'x'):
            broken = copy.deepcopy(report)
            broken['additions'][0]['new_fact_flags'] = flags
            self.assertTrue(rv.select_additions(broken, '1')['notices'])

    def test_additions_must_match_the_added_segments(self):
        report, _ = run('essay')
        moved = copy.deepcopy(report)
        moved['additions'][0]['segment'] = 99
        for broken in (moved, {**report, 'additions': [], 'default_selected_additions': []}):
            with self.assertRaises(InputError):
                rv.select_additions(broken, 'none')

    def test_addition_metadata_never_discards_a_finished_rewrite(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][1].update(reason='가' * 301, addition_kind='none')
        report, _ = run(fake=FakeModel(draft=draft))
        self.assertEqual((len(report['additions'][0]['reason']), report['additions'][0]['kind']), (300, 'detail'))
        self.assertTrue(any('종류가 없어' in w for w in report['warnings']))

    def test_long_code_copied_from_a_crlf_source_stays_whole(self):
        code = '```\n' + 'x = 1\n' * 200 + '```'
        text = f'앞이다.\n\n{code}\n\n뒤다.'.replace('\n', '\r\n')
        for copied in (code, code.replace('\n', '\r\n')):
            report = self.host(text, [seg('앞이다.'), seg(copied, 'kept', para=True), seg('뒤다.', para=True)])
            self.assertEqual({r['verdict'] for r in report['core_check']['items']}, {'kept'})
            self.assertNotIn('\r', report['result_text'])
            self.assertFalse(any('세 문장' in w for w in report['warnings']))
        with self.assertRaises(InputError):
            self.host(text, [seg('가' * 801)])

    def test_table_rows_joined_on_one_line_are_changed(self):
        rows = ['| 이름 | 값 |', '| --- | --- |', '| 가 | 하나 |']
        text = '표다.\n\n' + '\n'.join(rows) + '\n\n끝이다.'
        joined = self.host(text, [seg('표다.')] + [seg(r, 'kept', para=not n) for n, r in enumerate(rows)])
        self.assertEqual([r['verdict'] for r in joined['core_check']['items']], ['changed'] * 3)
        whole = self.host(text, [seg('표다.'), seg('\n'.join(rows), 'kept', para=True), seg('끝이다.', para=True)])
        self.assertEqual([r['verdict'] for r in whole['core_check']['items']], ['kept'] * 3)

    def test_item_limits_stop_before_the_first_model_call(self):
        fake = FakeModel()
        with self.assertRaises(InputError):
            run('blog', text=' '.join(f'{n}번 손님은 {n + 100}원을 냈다.' for n in range(1, 60)), fake=fake)
        self.assertEqual(fake.calls, [])
        with self.assertRaises(InputError):
            rv.host_task(' '.join(f'{n}번.' for n in range(1, 90)), source='ai', genre='blog')
        # 50 fixed items and as many model items as the schema allows fit together.
        text = ' '.join(f'{n}번 손님이 왔다.' for n in range(1, 51))
        items = [{'type': 'event', 'summary': f'손님 {n}', 'quote': '손님이 왔다', 'modality': 'none'} for n in range(60)]
        self.assertEqual(len(rv.validate_core(text, {'items': items})['items']), 110)

    def test_checker_answers_are_read_strictly(self):
        kept = {'id': 'K2', 'verdict': 'kept', 'segments': [5], 'note': ''}
        missing = {'id': 'K2', 'verdict': 'missing', 'segments': [], 'note': ''}
        for rows in ([missing, kept], [kept, missing]):
            report, _ = run(fake=FakeModel(check={'items': rows}))
            self.assertEqual(report['status'], 'unconfirmable')
        report, _ = run(fake=FakeModel(check={'items': [{**missing, 'verdict': 'changed'}]}))
        self.assertEqual(report['core_check']['items'][1]['verdict'], 'changed')

    def test_voice_sample_is_for_tone_only(self):
        _, fake = run('essay', source='human', voice='다른 글입니다. 짧게 씁니다.')
        self.assertIn(rv.VOICE_SAMPLE_RULE, fake.calls[1]['instruction'])
        _, fake = run('essay', source='human')
        self.assertNotIn(rv.VOICE_SAMPLE_RULE, fake.calls[1]['instruction'])

    def test_summary_names_what_is_not_kept_and_the_length(self):
        draft = copy.deepcopy(GOOD_DRAFT)
        draft['segments'][2] = seg('버스는 약 7분 후에 온다고 떠 있었다. 버스는 늦게 왔다.')
        report, _ = run(fake=FakeModel(draft=draft))
        text = '\n'.join(rv.summary_lines(report))
        self.assertIn('빠짐 · 2분', text)
        self.assertIn('분량 원문의', text)
        self.assertIn('이유: 추위를 감각으로', text)

    def test_screen_brings_a_result_back_when_the_text_is_restored(self):
        script = (ROOT / 'src/clearwrite/web/app.js').read_text(encoding='utf-8')
        listener = script.split("$('input').addEventListener('input',() => {", 1)[1].split('\n  });', 1)[0]
        self.assertIn('state.result.source_text===text) state.generatedAt=state.generation;', listener)
        self.assertIn('state.revive.report.source_text===text) state.revive.generation=state.generation;', listener)
        # A pick still on its way when the text changes is not applied, so it is not shown as applied either.
        reapply = script.split('async function reapplySelected(nextIds)', 1)[1].split('\n  }\n', 1)[0]
        self.assertIn('if (generation!==state.generation) {', reapply)
        self.assertEqual(reapply.count('state.selectedIds=previousIds;'), 2)


if __name__ == '__main__':
    unittest.main()
