"""우리말 편집자 (woorimal) persona: optional Korean-expression editing that keeps every existing gate."""
# ruff: noqa: E402
from __future__ import annotations
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from clearwrite import cli
from clearwrite.core import InputError, prepare, text_hash
from clearwrite.personas import BUILTIN_PERSONAS, DEFAULT_PERSONA, PERSONAS, gate_options, get_persona, resolve_style
from clearwrite.ui import PAGE

spec = importlib.util.spec_from_file_location('persona_compare', ROOT / 'scripts/persona_compare.py')
PC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(PC)

TEXT = ('관리사무소에서는 배관 교체 공사의 진행을 위해 단수 조치를 실시할 예정입니다. '
        '단수는 12월 27일 오전 9시부터 약 6시간 동안 이루어지며, 종료 시간은 1시간 늦어질 수 있습니다.')
GOOD = {'original': '공사의 진행을 위해 단수 조치를 실시할 예정입니다.', 'replacement': '공사를 하려고 물을 끊을 예정입니다.',
        'reason': '명사화 서술을 동사로 풂', 'rule': '한자어 명사화'}
NUMBER = {'original': '약 6시간 동안 이루어지며', 'replacement': '약 5시간 동안 이어지며', 'reason': '잘못된 제안', 'rule': '번역투'}
HEDGE = {'original': '1시간 늦어질 수 있습니다.', 'replacement': '1시간 늦어집니다.', 'reason': '잘못된 제안', 'rule': '번역투'}


class CatalogTests(unittest.TestCase):
    def test_is_optional_and_default_is_unchanged(self):
        self.assertEqual(DEFAULT_PERSONA, 'editor')
        self.assertEqual(get_persona(None).id, 'editor')
        self.assertNotIn('woorimal', BUILTIN_PERSONAS)

    def test_settings(self):
        persona = get_persona('woorimal')
        self.assertEqual(persona.label, '우리말 편집자')
        self.assertEqual((persona.intensity, persona.max_change, persona.policy), ('strong', .5, 'safe-subset'))
        self.assertEqual(resolve_style(persona).id, 'keep')
        self.assertFalse(persona.restructure)
        # The default 0.85 length floor applies: the document may not shrink below 85% of its length.
        self.assertEqual(gate_options(persona)['min_retention'], .85)
        self.assertTrue(gate_options(persona)['local_compression'])

    def test_old_unreleased_id_is_gone(self):
        # pakhun was never released; the novelist name moved to the planned revive feature.
        self.assertNotIn('pak' + 'hun', PERSONAS)
        with self.assertRaises(InputError):
            get_persona('pak' + 'hun')

    def test_existing_personas_keep_their_order(self):
        self.assertEqual(list(PERSONAS)[:7], ['proofreader', 'editor', 'formal', 'columnist', 'plain', 'friendly', 'natural'])

    def test_editor_page_lists_the_persona(self):
        self.assertIn('value="woorimal"', PAGE)
        self.assertIn('우리말 편집자', PAGE)


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.instruction = prepare(TEXT, mode='publish', persona='woorimal')['instruction']

    def test_neutral_editor_not_a_novelist_voice(self):
        self.assertIn('우리말 편집자', self.instruction)
        self.assertIn('인물 연기가 아니다', self.instruction)
        self.assertIn('실존 작가의 문장 흉내', self.instruction)
        # The novelist voice belongs to the planned revive feature, not to polish personas.
        for word in ('박훈', '동동', '소설가'):
            self.assertNotIn(word, self.instruction)
            for persona in PERSONAS.values():
                self.assertNotIn(word, persona.label + persona.summary + persona.guidance)

    def test_lists_observable_rules(self):
        for cue in ('번역투', "'~을 통해(서)'", '이중 피동', '진행하다·실시하다·수행하다·이루어지다',
                    '우리말 어순', '문장 리듬', '생활 어휘', "notes(category='specificity')"):
            with self.subTest(cue=cue):
                self.assertIn(cue, self.instruction)

    def test_meaning_and_length_limits_stay(self):
        self.assertIn('부정·가능성·조건', self.instruction)
        self.assertIn('강도를 바꾸지 않는다', self.instruction)
        self.assertIn('줄이는 것이 목적이 아니다', self.instruction)
        self.assertIn('주체를 지어내지 않고', self.instruction)
        self.assertIn('전문용어·법률·학술 용어·고유명사·제품명은 우리말로 바꾸지 않는다', self.instruction)
        self.assertIn('한 편집은 한 문장을 넘지 않게', self.instruction)

    def test_preserve_mode_ignores_the_persona(self):
        self.assertNotIn('우리말 편집자', prepare(TEXT, mode='preserve', persona='woorimal')['instruction'])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.source = self.root / 'in.txt'
        self.source.write_text(TEXT, encoding='utf-8')

    def tearDown(self):
        self.folder.cleanup()

    def apply(self, *edits, persona='woorimal'):
        plan = self.root / 'proposals.json'
        plan.write_text(json.dumps({'schema_version': '1.0', 'source_sha256': text_hash(TEXT), 'edits': list(edits)},
                                   ensure_ascii=False), encoding='utf-8')
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(['apply', str(self.source), '--proposals', str(plan), '--persona', persona,
                             '-o', str(self.root / 'out.txt'), '--report', str(self.root / 'report.json'), '--force'])
        return code, json.loads((self.root / 'report.json').read_text(encoding='utf-8'))

    def test_keeps_passing_edits_and_rejects_number_and_hedge_changes(self):
        code, report = self.apply(GOOD, NUMBER, HEDGE)
        self.assertEqual(code, 0)
        self.assertEqual([e['original'] for e in report['applied_edits']], [GOOD['original']])
        reasons = {e['edit']['original']: e['reason'] for e in report['rejected_edits']}
        self.assertEqual(reasons[NUMBER['original']], 'numbers_units_or_order_changed')
        self.assertEqual(reasons[HEDGE['original']], 'scope_negation_or_modality_changed')
        self.assertIn('6시간', report['text'])
        self.assertIn('늦어질 수 있습니다', report['text'])
        self.assertEqual(report['persona']['id'], 'woorimal')
        written = (self.root / 'out.txt').read_text(encoding='utf-8')
        self.assertEqual(written, report['text'])
        self.assertIn(GOOD['replacement'], written)
        self.assertNotIn(GOOD['original'], written)

    def test_builtin_backend_rejects_the_persona(self):
        error = io.StringIO()
        with contextlib.redirect_stderr(error), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['rewrite', str(self.source), '--persona', 'woorimal']), 3)
        self.assertIn('builtin 규칙은 페르소나 말투나 문법 스타일을 적용하지 못합니다', error.getvalue())


class SignalTests(unittest.TestCase):
    def test_counts_translationese_and_nominal_predicates(self):
        heavy = PC.signals('이 문제에 대해 논의를 진행했습니다. 회의를 통해 결정이 이루어졌습니다.')
        plain = PC.signals('이 문제를 논의했습니다. 회의에서 결정했습니다.')
        self.assertEqual(heavy['counts']['translationese'], 2)
        self.assertEqual(heavy['counts']['nominal_predicate'], 2)
        self.assertEqual(plain['expression_total_per_1000'], 0.0)
        self.assertGreater(heavy['expression_total_per_1000'], plain['expression_total_per_1000'])

    def test_sentence_split_keeps_decimals(self):
        self.assertEqual(PC.signals('값은 3.14입니다. 다음 값은 2.5입니다.')['sentences'], 2)

    def test_location_and_plain_suffix_cases(self):
        self.assertEqual(PC.signals('열쇠는 책상에 있어요.')['counts']['translationese'], 0)
        self.assertEqual(PC.signals('이 업무에 있어서 기준이 있다. 이 업무에 있어 중요하다.')['counts']['translationese'], 2)
        self.assertEqual(PC.signals('정치적 판단과 정치적인 판단.')['counts']['jeok_suffix'], 2)

    def test_ge_doeda_is_counted_apart_from_double_passive(self):
        counts = PC.signals('친구를 만나게 되었다. 문이 열리게 됩니다. 글이 쓰여지게 되었다. 일이 되어진다.')['counts']
        self.assertEqual(counts['ge_doeda'], 2)
        self.assertEqual(counts['double_passive'], 2)

    def test_unterminated_and_unspaced_sentences(self):
        self.assertEqual(PC.signals('오늘은 맑다')['sentences'], 1)
        self.assertEqual(PC.window('오늘은 맑다', 3), '오늘은 맑다')
        self.assertEqual(PC.signals('완료했다.다시 시작했다.')['sentences'], 2)
        self.assertEqual(PC.signals('"뭐 어디 빈자리가 있어야지."\n그는 웃었다.')['sentences'], 2)

    def test_sentence_split_keeps_urls(self):
        self.assertEqual(PC.signals('누리집(hipass.co.kr)에서 신청한다. 그다음 기다린다.')['sentences'], 2)

    def test_rhythm_metrics(self):
        flat = PC.signals('가나다라마바사아자차. 가나다라마바사아자차. 가나다라마바사아자차.')
        mixed = PC.signals('짧다. ' + '가나다라마바사아자차카타파하' * 5 + '. 다시 짧다.')
        self.assertEqual((flat['sentence_len_cv'], flat['adjacent_change'], flat['short_share']), (0.0, 0.0, 1.0))
        self.assertGreater(mixed['sentence_len_cv'], .5)
        self.assertGreater(mixed['adjacent_change'], 1)
        self.assertEqual(mixed['long_share'], round(1 / 3, 3))

    def test_window_takes_whole_leading_sentences(self):
        self.assertEqual(PC.window('하나 둘 셋. 넷 다섯. 여섯.', 4), '하나 둘 셋.')
        self.assertEqual(PC.window('하나 둘 셋. 넷 다섯. 여섯.', 7), '하나 둘 셋. 넷 다섯.')

    def test_external_human_text_is_never_written(self):
        secret = '이 문장은 저장소에 남으면 안 되는 사람 글 발췌다.'
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'human.jsonl'
            source.write_text(json.dumps({'id': 'h1', 'genre': 'essay', 'title': 't', 'author': 'a', 'year': 1930,
                                          'source_url': 'https://example.org/h1', 'license': 'PD', 'text': secret},
                                         ensure_ascii=False) + '\n', encoding='utf-8')
            (root / 'ex').mkdir()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(PC.main(['--examples', str(root / 'ex'), '--corpus', str(ROOT / 'data/corpus.jsonl'),
                                          '--human-texts', str(source), '--out', str(root / 'out')]), 0)
            for name in ('persona_compare.json', 'persona_compare.md'):
                written = (root / 'out' / name).read_text(encoding='utf-8')
                self.assertNotIn(secret, written)
                self.assertIn('https://example.org/h1', written)
                self.assertNotIn('저장소에 남으면', written)
            data = json.loads((root / 'out/persona_compare.json').read_text(encoding='utf-8'))
            self.assertEqual(set(data['human_external'][0]), {'id', 'genre', 'title', 'author', 'year', 'source_url',
                                                              'license', 'group', 'sha256', 'signals', 'signals_window'})
            self.assertEqual(len(data['human_external'][0]['sha256']), 64)

    def test_preservation_reports_number_changes_without_budget_noise(self):
        result = PC.preservation('기간은 6시간입니다.', '기간은 5시간입니다.')
        self.assertIn('numbers_units_or_order_changed', result['failures'])
        self.assertNotIn('change_budget_exceeded', PC.preservation('가나다라마바사.', '아자차카타파하.')['failures'])

    def test_disclaimer_rejects_probability_reading(self):
        self.assertIn('AI 작성 확률', PC.DISCLAIMER)
        self.assertIn('아닙니다', PC.DISCLAIMER)

    def test_tables_survive_pipes_and_reserved_genre_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'ex').mkdir()
            (root / 'ex/a.txt').write_text('긴 문장 하나다. ' * 60, encoding='utf-8')
            (root / 'ex/a.on.txt').write_text('긴 문장 하나다. ' * 60, encoding='utf-8')
            source = root / 'human.jsonl'
            rows = [{'id': f'h{n}', 'genre': genre, 'title': 't', 'author': 'a', 'year': 1930,
                     'source_url': 'https://example.org', 'license': 'PD', 'text': '짧다. 조금 더 긴 문장이다.'}
                    for n, genre in enumerate(('전체', '합계', '소설|수필'))]
            source.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(PC.main(['--examples', str(root / 'ex'), '--human-texts', str(source),
                                          '--variants', ' on, ', '--window', '20', '--out', str(root / 'out')]), 0)
            text = (root / 'out/persona_compare.md').read_text(encoding='utf-8')
            self.assertIn('사람(소설\\|수필)', text)
            self.assertIn('| 예시 on |', text)
            data = json.loads((root / 'out/persona_compare.json').read_text(encoding='utf-8'))
            example = data['examples'][0]
            # The length-matched table windows the examples too, not only the human texts.
            self.assertLess(example['original_window']['chars_no_space'], example['original']['chars_no_space'])
            self.assertLess(example['variants']['on']['signals_window']['sentences'], example['variants']['on']['signals']['sentences'])

    def test_compare_writes_tables_from_example_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'a.txt').write_text('회의를 통해 결정이 이루어졌습니다. 기간은 6시간입니다.', encoding='utf-8')
            (root / 'a.on.txt').write_text('회의에서 결정했습니다. 기간은 6시간입니다.', encoding='utf-8')
            corpus = root / 'corpus.jsonl'
            corpus.write_text(json.dumps({'id': 'h', 'language': 'ko', 'group': 'human_reference', 'genre': 'x',
                                          'source_url': 'https://example.org', 'license': 'PD', 'text': '사람이 쓴 글이다.'},
                                         ensure_ascii=False) + '\n', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(PC.main(['--examples', str(root), '--corpus', str(corpus), '--variants', 'on',
                                          '--out', str(root / 'out')]), 0)
            data = json.loads((root / 'out/persona_compare.json').read_text(encoding='utf-8'))
            self.assertEqual(data['examples'][0]['variants']['on']['failures'], [])
            self.assertLess(data['examples'][0]['variants']['on']['signals']['expression_total_per_1000'],
                            data['examples'][0]['original']['expression_total_per_1000'])
            self.assertIn('https://example.org', (root / 'out/persona_compare.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
