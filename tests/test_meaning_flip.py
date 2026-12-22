"""Edits that turn a statement into its opposite. Reported as gaps in reports/academic-word/REPORT.md."""
import json
from pathlib import Path
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from clearwrite.core import SCRIPT_DIGITS_RE, apply_plan, direction_changed, resolve_proposals, text_hash, verify

KNOWN_GAPS = (('이는 활성 감소의 한 원인이다.', '이는 활성 감소의 원인이다.'),
              ('회상 점수가 높은 경향이 있었다.', '회상 점수가 높았다.'),
              ('Okafor 등(2017)은 이를 보고했다.', 'Okafer 등(2017)은 이를 보고했다.'))


def gate(before, after):
    """Reasons from the document check and from the per-edit check."""
    plan = resolve_proposals(before, {'schema_version': '1.0', 'source_sha256': text_hash(before), 'edits': [
        {'original': before, 'replacement': after, 'reason': 'x', 'rule': 'x'}]})
    rejected = apply_plan(before, plan, max_change=.5, guard_hedging=True)['rejected_edits']
    return verify(before, after, max_change=.5, guard_hedging=True)['failures'], [r['reason'] for r in rejected]


class MeaningFlipTests(unittest.TestCase):
    def assertFlip(self, before, after):
        document, edits = gate(before, after)
        self.assertIn('direction_changed', document)
        self.assertEqual(edits, ['direction_changed'])

    # The six distortions that passed every check on 2026-12-23.
    def test_1_high_to_low(self):
        self.assertFlip('분석기 B의 성능이 더 높았다.', '분석기 B의 성능이 더 낮았다.')

    def test_2_positive_to_negative_correlation(self):
        self.assertFlip('약한 정적 상관관계가 있었다.', '약한 부적 상관관계가 있었다.')

    def test_3_weeks_to_months(self):
        self.assertFlip('프로그램에 12주 동안 참여했다.', '프로그램에 12달 동안 참여했다.')

    # Known gaps: these weaken or misattribute a claim, they do not reverse it. A cue list for them would
    # also need a new line in the academic instruction, checked with live models.
    def test_known_gaps_run_through_both_checks(self):
        # An expected failure would also hide a crash, so the plain result is pinned here.
        for before, after in KNOWN_GAPS:
            with self.subTest(before=before):
                self.assertEqual(gate(before, after), ([], []))

    @unittest.expectedFailure
    def test_4_one_cause_to_the_cause(self):
        self.assertTrue(gate(*KNOWN_GAPS[0])[0])

    @unittest.expectedFailure
    def test_5_tendency_dropped(self):
        self.assertTrue(gate(*KNOWN_GAPS[1])[0])

    @unittest.expectedFailure
    def test_6_author_name_outside_parentheses(self):
        self.assertTrue(gate(*KNOWN_GAPS[2])[0])

    def test_other_opposites(self):
        for before, after in (
            ('환자 수가 늘었다.', '환자 수가 줄었다.'), ('비용이 줄어들었다.', '비용이 늘어났다.'),
            ('효과가 컸다.', '효과가 작았다.'), ('응답자가 많았다.', '응답자가 적었다.'),
            ('반응이 빨랐다.', '반응이 느렸다.'), ('결합이 강하다.', '결합이 약하다.'), ('대기 시간이 길다.', '대기 시간이 짧다.'),
            ('차이가 유의미하다.', '차이가 무의미하다.'), ('결과는 긍정적이다.', '결과는 부정적이다.'),
            ('조건이 유리하다.', '조건이 불리하다.'), ('시도가 성공했다.', '시도가 실패했다.'),
            ('최댓값을 썼다.', '최솟값을 썼다.'), ('실험 이전의 값이다.', '실험 이후의 값이다.'),
            ('A는 높고 B는 낮다.', 'A는 낮고 B는 높다.'), ('높은 위험과 낮은 비용이다.', '낮은 위험과 높은 비용이다.'),
            ('high risk, low cost', 'low risk, high cost'), ('긴 대기와 짧은 처리였다.', '짧은 대기와 긴 처리였다.'),
            ('The effect was positive.', 'The effect was negative.'), ('The signal was stronger.', 'The signal was weaker.'),
            ('The rate was high.', 'The rate was low.'),
        ):
            with self.subTest(before=before):
                self.assertFlip(before, after)

    def test_presence_flips_stay_blocked(self):
        for before, after in (('차이가 있었다.', '차이가 없었다.'), ('차이는 유의하였다.', '차이는 유의하지 않았다.'),
                              ('재현이 가능하다.', '재현이 불가능하다.'), ('값이 증가했다.', '값이 감소했다.')):
            with self.subTest(before=before):
                document, edits = gate(before, after)
                self.assertTrue(document)
                self.assertTrue(edits)

    def test_same_meaning_edits_pass(self):
        for before, after in (
            ('성능이 높은 것으로 나타났다.', '성능이 높았다.'), ('점수가 높아질 수록 좋다.', '점수가 높아질수록 좋다.'),
            ('낮에 작업을 시작했다.', '낮에 일을 시작했다.'),
            ('12주 간의 프로그램이다.', '12주간의 프로그램이다.'), ('12 주 동안 했다.', '12주 동안 했다.'),
            ('많은 수의 사람이 왔다.', '사람이 많이 왔다.'), ('작은 크기의 표본이다.', '크기가 작은 표본이다.'),
            ('양이 적은 편이었고 큰 변화를 보였다.', '양이 적었고 크게 변했다.'),
            ('A는 높고 B는 낮은 것으로 나타났다.', 'A는 높고 B는 낮았다.'),
            ('낮은 온도에서 높은 값을 보였다.', '높은 값을 낮은 온도에서 보였다.'),
            ('더 높은 값과 낮은 비용이다.', '높은 값과 더 낮은 비용이다.'),
        ):
            with self.subTest(before=before):
                self.assertEqual(gate(before, after), ([], []))
        # Blocked for its length, which is another check's decision, not as a flip.
        document, edits = gate('높은 수준의 정확도를 보였다.', '정확도가 뛰어났다.')
        self.assertNotIn('direction_changed', document + edits)

    def test_unrelated_edits_far_apart_are_not_read_as_a_flip(self):
        before = '높은 수준의 정확도를 얻었다. 그 사이 문장은 그대로 둔다. 회수율은 부족했다.'
        after = '좋은 정확도를 얻었다. 그 사이 문장은 그대로 둔다. 회수율은 낮았다.'
        self.assertNotIn('direction_changed', verify(before, after, max_change=.5)['failures'])

    def test_repetitive_text_does_not_stall_the_check(self):
        # Exact word matching grows with the cube of the repeats: 1,000 words took 4.5 s, 2,000 took 33 s.
        start = time.process_time()
        direction_changed('가 높 ' * 500, '높 나 ' * 500 + '낮다')
        self.assertLess(time.process_time() - start, 2)

    def test_reordered_clauses_pass(self):
        for before, after in (
            ('risk is high; cost is low; demand is steady.', 'cost is low; risk is high; demand is steady.'),
            ('A의 값은 크다. 또한 B의 값은 작다.', 'B의 값은 작다. 또한 A의 값은 크다.'),
        ):
            with self.subTest(before=before):
                self.assertFalse(direction_changed(before, after))

    def test_size_as_a_reason_is_checked_but_size_as_a_noun_is_not(self):
        self.assertTrue(direction_changed('오차가 크기 때문에 재검사했다.', '오차가 작아서 재검사했다.'))
        self.assertTrue(direction_changed('오차가 작기 때문에 재검사했다.', '오차가 크기 때문에 재검사했다.'))
        self.assertFalse(direction_changed('오차가 크기 때문에 재검사했다.', '오차가 커서 재검사했다.'))
        self.assertFalse(direction_changed('작은 크기의 표본이다.', '크기가 작은 표본이다.'))

    def test_exponent_check_stays_fast_on_long_runs(self):
        for run in ('a' * 12000, '1' * 12000, '1,111' * 2400, '1.' * 6000):
            start = time.process_time()
            SCRIPT_DIGITS_RE.findall(run)
            self.assertLess(time.process_time() - start, 1)
        self.assertEqual(SCRIPT_DIGITS_RE.findall('3,500 m², 1.5×10⁻³, 5 mmol L⁻¹, 3,5² CO₂'),
                         ['3,500 m²', '10⁻³', 'L⁻¹', '5²', 'CO₂'])

    def test_no_stored_live_edit_is_blocked(self):
        edits = []
        for path in (ROOT / 'examples/woorimal').glob('*.json'):
            edits += json.loads(path.read_text(encoding='utf-8'))['proposed_plan']['edits']
        for call in json.loads((ROOT / 'reports/academic-word/results.json').read_text(encoding='utf-8'))['calls']:
            edits += call.get('proposals', [])
        self.assertGreater(len(edits), 100)
        self.assertEqual([e['original'] for e in edits if direction_changed(e['original'], e['replacement'])], [])


if __name__ == '__main__':
    unittest.main()
