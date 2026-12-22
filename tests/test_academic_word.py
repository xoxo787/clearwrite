"""Defects found by the 2026-12-23 live-model and Word check (reports/academic-word/REPORT.md)."""
import io
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from clearwrite.comparison import comparison
from clearwrite.core import InputError, apply_plan, number_signature, prepare, resolve_proposals, text_hash, verify
from clearwrite.export import W_NS, export_docx_tracked


def w(tag):
    return f'{{{W_NS}}}{tag}'


def report(text, original, replacement):
    plan = resolve_proposals(text, {'schema_version': '1.0', 'source_sha256': text_hash(text), 'edits': [
        {'original': original, 'replacement': replacement, 'reason': '이유', 'rule': 'wording'}]})
    result = apply_plan(text, plan)
    if not result['applied_edits']:
        raise AssertionError(result['rejected_edits'])
    result.update(comparison(text, result), source_text=text)
    return result


class AcademicNumberTests(unittest.TestCase):
    def test_changed_statistics_and_scientific_notation_are_blocked(self):
        for before, after in (
            ('상관관계가 나타났다(r = .28, p = .013).', '상관관계가 나타났다(r = .28, p = .031).'),
            ('상관관계가 나타났다(r = .28).', '상관관계가 나타났다(r = -.28).'),
            ('상관은 r = −.28이었다.', '상관은 r = .28이었다.'),
            ('농도는 10⁻³ mol이었다.', '농도는 10⁻⁵ mol이었다.'),
            ('속도 상수는 0.021 min⁻¹이었다.', '속도 상수는 0.021 min⁻²이었다.'),
            ('CO₂ 농도를 쟀다.', 'CO₃ 농도를 쟀다.'),
            ('넓이는 2 m², 길이는 3 m이다.', '넓이는 2 m, 길이는 3 m²이다.'),
            ('농도는 5 mmol L⁻¹이다.', '농도는 5 mmol mL⁻¹이다.'),
            ('파장은 365 nm이었다.', '파장은 365 pm이었다.'),
            ('입자는 5 µm이었다.', '입자는 5 pm이었다.'),
            ('혈압은 4.2 mmHg 감소하였다.', '혈압은 4.2 cmHg 감소하였다.'),
        ):
            with self.subTest(before=before):
                self.assertIn('numbers_units_or_order_changed', verify(before, after, max_change=.5)['failures'])
                plan = resolve_proposals(before, {'schema_version': '1.0', 'source_sha256': text_hash(before), 'edits': [
                    {'original': before, 'replacement': after, 'reason': 'x', 'rule': 'x'}]})
                rejected = apply_plan(before, plan, max_change=.5)
                self.assertEqual([r['reason'] for r in rejected['rejected_edits']], ['numbers_units_or_order_changed'])
                self.assertEqual(rejected['text'], before)

    def test_wording_edits_around_the_same_values_still_pass(self):
        for before, after in (
            ('상관관계가 보여졌다(r = .28, p = .013).', '상관관계가 나타났다(r = .28, p = .013).'),
            ('속도 상수는 0.021 min⁻¹로 관찰되어졌다.', '속도 상수는 0.021 min⁻¹로 관찰되었다.'),
            ('파장은 365nm로 측정되어졌다.', '파장은 365 nm로 측정되었다.'),
            ('12주 간의 프로그램이었다.', '12주간의 프로그램이었다.'),
            ('CO₂ 농도는 3 ppm으로 측정되어졌다.', '3 ppm의 CO₂ 농도가 측정되었다.'),
        ):
            with self.subTest(before=before):
                self.assertTrue(verify(before, after, max_change=.5, guard_hedging=True)['passed'])

    def test_huge_limits_are_an_input_error(self):
        for limits in ({'max_change': 10 ** 400}, {'min_retention': 10 ** 400}, {'max_change': float('nan')},
                       {'min_retention': float('inf')}):
            with self.subTest(limits=str(limits)[:30]), self.assertRaises(InputError):
                verify('가나다', '가나다', **limits)
        plan = {'schema_version': '1.0', 'source_sha256': text_hash('가나다'), 'edits': []}
        with self.assertRaises(InputError):
            apply_plan('가나다', plan, min_retention=10 ** 400)

    def test_ordinary_numbers_keep_their_signature(self):
        self.assertEqual(number_signature('값은 0.013, 버전은 1.2.3, 범위는 1.9–6.5이고 12,400건이다.'),
                         ['0.013', '1.2.3', '1.9–6.5', '12,400건'])


class AcademicInstructionTests(unittest.TestCase):
    def test_academic_task_states_the_cue_rule_the_gate_enforces(self):
        # Live run: 3 of 3 `editor` papers were discarded whole because the model dropped one
        # redundant '만약', '볼 수 있는' or '할 수 있겠다' that the gate counts.
        text = '만약 약물 치료를 받고 있는 경우라면 상의가 필요하다.'
        task = prepare(text, mode='academic')['instruction']
        for cue in ('만약', '경우', '수 있다', '이상', '군더더기로 보여도'):
            self.assertIn(cue, task)
        self.assertNotIn('군더더기로 보여도', prepare(text, mode='personal')['instruction'])

    def test_the_gate_itself_is_not_relaxed(self):
        for before, after in (('만약 약을 먹는 경우라면 상의한다.', '약을 먹는 경우라면 상의한다.'),
                              ('주의가 필요하다고 할 수 있겠다.', '주의가 필요하다.')):
            self.assertIn('scope_negation_or_modality_changed',
                          verify(before, after, max_change=.5, guard_hedging=True)['failures'])


class WordFileTests(unittest.TestCase):
    def parts(self, rep):
        with zipfile.ZipFile(io.BytesIO(export_docx_tracked(rep))) as z:
            return {n: z.read(n) for n in z.namelist()}

    def texts(self, rep, skip):
        """One string per Word paragraph, as if every change were accepted or rejected."""
        root = ET.fromstring(self.parts(rep)['word/document.xml'])
        out = []
        for p in root.iter(w('p')):
            dropped = {id(e) for kind in p.iter(w(skip)) for e in kind.iter()}
            style = p.find(f'{w("pPr")}/{w("pStyle")}')  # a Word heading stands for its # marks
            mark = '' if style is None else '#' * int(style.get(w('val')).removeprefix('Heading')) + ' '
            out.append(mark + ''.join('\n' if e.tag == w('br') else (e.text or '') for e in p.iter()
                                      if e.tag in (w('t'), w('delText'), w('br')) and id(e) not in dropped))
        return '\n'.join(out)

    def test_windows_line_endings_leave_no_stray_characters(self):
        for text, original, replacement in (
            ('# 제목\r\n\r\n이와 같은 방식이다.\r\n둘째 문단이다.\r\n', '이와 같은', '이런'),
            ('첫 문장은 끝난다.\r\n둘째 문장이다.\r\n셋째.', '끝난다.\r\n둘째', '끝나고,\r\n둘째'),
            # Edit borders that fall between \\r and \\n.
            ('첫 문장이다.\r\n둘째 문장이다.', '\n둘째', '\n두 번째'),
            ('첫 문장이다.\r\n둘째 문장이다.', '문장이다.\r', '문장입니다.\r'),
        ):
            with self.subTest(text=text):
                rep = report(text, original, replacement)
                raw = self.parts(rep)['word/document.xml']  # parsing would turn a stray CR into LF
                self.assertFalse(b'\r' in raw or b'&#13;' in raw)
                self.assertEqual(self.texts(rep, 'del'), rep['text'].replace('\r\n', '\n'))
                self.assertEqual(self.texts(rep, 'ins'), text.replace('\r\n', '\n'))

    def test_an_edit_that_starts_inside_a_windows_line_ending_keeps_every_break(self):
        text = '첫 문장이다.\r\n둘째 문장이다.'
        cut = text.index('\n')
        for end, replacement in ((cut, '끼운 말.'), (cut + 1, '끼운 말.'), (cut + 1, '')):
            with self.subTest(end=end, replacement=replacement):
                accepted = text[:cut] + replacement + text[end:]
                rep = report(text, '첫', '첫')
                rep['applied_edits'] = [dict(rep['applied_edits'][0], start=cut, end=end, original=text[cut:end], replacement=replacement)]
                rep['text'] = accepted
                self.assertEqual(self.texts(rep, 'del'), accepted.replace('\r\n', '\n').replace('\r', '\n'))
                self.assertEqual(self.texts(rep, 'ins'), text.replace('\r\n', '\n'))

    def test_korean_font_and_language_are_declared(self):
        parts = self.parts(report('이와 같은 방식이다.', '이와 같은', '이런'))
        self.assertIn(b'/word/styles.xml', parts['[Content_Types].xml'])
        self.assertIn(b'styles.xml', parts['word/_rels/document.xml.rels'])
        defaults = ET.fromstring(parts['word/styles.xml']).find(f'{w("docDefaults")}/{w("rPrDefault")}/{w("rPr")}')
        self.assertEqual(defaults.find(w('rFonts')).get(w('eastAsia')), 'Malgun Gothic')
        self.assertEqual(defaults.find(w('lang')).get(w('eastAsia')), 'ko-KR')

    def test_word_does_not_draw_gaps_that_look_like_spacing_edits(self):
        # Word pads digits and Latin letters next to Hangul by default: 84명 is drawn like 84 명.
        parts = self.parts(report('이와 같은 방식이다.', '이와 같은', '이런'))
        para = ET.fromstring(parts['word/styles.xml']).find(f'{w("docDefaults")}/{w("pPrDefault")}/{w("pPr")}')
        for tag in ('autoSpaceDE', 'autoSpaceDN'):
            self.assertIsNotNone(para.find(w(tag)), tag)
            self.assertEqual(para.find(w(tag)).get(w('val')), '0')


if __name__ == '__main__':
    unittest.main()
