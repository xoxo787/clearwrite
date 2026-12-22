"""Word export draws headings, lists, tables and footnotes as Word formatting (reports/word-format/CRITERIA.md).

The reader below turns the .docx back into Markdown, as if every change were accepted or rejected, without
using any code from the exporter. Equal text therefore means that no character was lost or moved.
"""
import contextlib
import http.client
import io
import json
from pathlib import Path
import random
import sys
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
import zipfile
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from clearwrite import cli, ui
from clearwrite.core import InputError
from clearwrite.export import W_NS, export_docx, export_docx_tracked

ROOT = Path(__file__).resolve().parents[1]


def lf(text):
    return text.replace('\r\n', '\n').replace('\r', '\n')


def w(tag):
    return f'{{{W_NS}}}{tag}'


def report(text, *edits):
    """A report with the given (original, replacement[, start]) edits; no gate runs, so any edit can be tried."""
    applied, out, cursor = [], [], 0
    for original, replacement, *at in edits:
        start = at[0] if at else text.index(original, cursor)
        applied.append({'start': start, 'end': start + len(original), 'original': original,
                        'replacement': replacement, 'reason': '이유', 'rule': 'wording'})
        out += [text[cursor:start], replacement]
        cursor = start + len(original)
    return {'source_text': text, 'text': ''.join(out) + text[cursor:], 'applied_edits': applied,
            'before_segments': [], 'after_segments': [], 'changes': []}


class Reader:
    def __init__(self, raw):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.parts = {n: ET.fromstring(z.read(n)) for n in z.namelist()}
        self.body = self.parts['word/document.xml'].find(w('body'))
        self.levels = {}
        numbering = self.parts.get('word/numbering.xml')
        if numbering is not None:
            abstract = {a.get(w('abstractNumId')): a for a in numbering.iter(w('abstractNum'))}
            for num in numbering.iter(w('num')):
                self.levels[num.get(w('numId'))] = {
                    lvl.get(w('ilvl')): {c.tag.split('}')[1]: c.get(w('val')) for c in lvl}
                    for lvl in abstract[num.find(w('abstractNumId')).get(w('val'))].iter(w('lvl'))}

    def count(self, tag):
        return sum(1 for _ in self.body.iter(w(tag)))

    def styles(self):
        return [e.get(w('val')) for e in self.body.iter(w('pStyle'))]

    def inline(self, p, skip):
        """Paragraph text with bold, italic and footnote numbers written back as Markdown."""
        pieces = []

        def visit(node):
            for child in node:
                if child.tag == w(skip):
                    continue
                if child.tag == w('r'):
                    props = child.find(w('rPr'))
                    mark = '' if props is None else '**' * (props.find(w('b')) is not None) + '*' * (props.find(w('i')) is not None)
                    for e in child:
                        if e.tag in (w('t'), w('delText')):
                            pieces.append((mark, e.text or ''))
                        elif e.tag == w('br'):
                            pieces.append((mark, '\n'))
                        elif e.tag == w('footnoteReference'):
                            self.order.append(e.get(w('id')))
                            pieces.append((mark, f'[^{len(self.order)}]'))
                elif child.tag in (w('ins'), w('del')):
                    visit(child)
        visit(p)
        out, current = '', ''
        for mark, text in pieces:
            if text and mark != current:
                out += current[::-1] + mark
                current = mark
            out += text
        return out + current[::-1]

    def markdown(self, skip):
        self.order, lines, counters, widths = [], [], {}, {}
        for block in self.body:
            if block.tag == w('p'):
                props = block.find(w('pPr'))
                style = None if props is None else props.find(w('pStyle'))
                number = None if props is None else props.find(w('numPr'))
                prefix = ''
                if style is not None and style.get(w('val')).startswith('Heading'):
                    prefix = '#' * int(style.get(w('val'))[7:]) + ' '
                elif number is not None:
                    num, ilvl = number.find(w('numId')).get(w('val')), int(number.find(w('ilvl')).get(w('val')))
                    level = self.levels[num][str(ilvl)]
                    if level['numFmt'] == 'bullet':
                        marker = '- '
                    else:
                        counters[num] = counters.get(num, int(level['start']) - 1) + 1
                        marker = level['lvlText'].replace(f'%{ilvl + 1}', str(counters[num])) + ' '
                    widths[ilvl] = len(marker)
                    prefix = ' ' * sum(widths[i] for i in range(ilvl)) + marker
                lines.append(prefix + self.inline(block, skip))
            elif block.tag == w('tbl'):
                for index, row in enumerate(block.iter(w('tr'))):
                    cells = row.findall(w('tc'))
                    lines.append('| ' + ' | '.join('\n'.join(self.inline(p, skip) for p in c.findall(w('p'))) for c in cells) + ' |')
                    if index == 0:
                        rules = {None: '---', 'center': ':---:', 'right': '---:', 'left': ':---'}
                        aligns = [c.find(f'{w("p")}/{w("pPr")}/{w("jc")}') for c in cells]
                        lines.append('| ' + ' | '.join(rules[None if a is None else a.get(w('val'))] for a in aligns) + ' |')
        if self.order:
            notes = {n.get(w('id')): n for n in self.parts['word/footnotes.xml'].iter(w('footnote'))}
            for number, key in enumerate(self.order, 1):
                text = '\n'.join(self.inline(p, skip) for p in notes[key].findall(w('p')))
                lines.append(f'[^{number}]: ' + text.removeprefix(' '))  # the gap after Word's own number
        return '\n'.join(lines)

    accepted = property(lambda self: self.markdown('del'))
    rejected = property(lambda self: self.markdown('ins'))


SAMPLE = '''# 연구 보고

첫 문단은 **굵은 말**과 *기울인 말*을 담는다.

## 방법

1. 자료를 모은다.
2. 자료를 나눈다.
   - 첫째 묶음
   - 둘째 묶음
     - 더 작은 묶음
3. 결과를 적는다.

- 가 항목
- 나 항목

### 결과

| 방식 | 점수 | 비고 |
| --- | :---: | ---: |
| 가 방식 | 0.41 | 빠르다 |
| 나 방식 |  | 느리다 |

표를 보면 가 방식이 빠르다.[^1] 나 방식은 느리다.[^2]

[^1]: 같은 기계에서 쟀다.
[^2]: 두 번 쟀다.'''


class Base(unittest.TestCase):
    def check(self, text, *edits, notices=0, genre=None):
        rep = report(text, *edits)
        raw, told = export_docx(rep, genre=genre)
        doc = Reader(raw)
        self.assertEqual(doc.rejected, text.replace('\r\n', '\n'))
        self.assertEqual(doc.accepted, rep['text'].replace('\r\n', '\n'))
        self.assertEqual(len(told), notices, told)
        ids = [e.get(w('id')) for e in doc.parts['word/comments.xml']]
        self.assertEqual(len(ids), len(edits))
        for tag in ('commentRangeStart', 'commentRangeEnd', 'commentReference'):  # Word drops comments inside footnotes
            self.assertEqual(sorted(e.get(w('id')) for e in doc.body.iter(w(tag))), sorted(ids), tag)
        return doc

    def assertPlain(self, doc):
        for tag in ('pStyle', 'numPr', 'tbl', 'footnoteReference', 'b', 'i'):
            self.assertEqual(doc.count(tag), 0, tag)


class FormattingTests(Base):
    def test_every_supported_element_becomes_word_formatting(self):
        doc = self.check(SAMPLE)
        self.assertEqual([s for s in doc.styles() if s.startswith('Heading')], ['Heading1', 'Heading2', 'Heading3'])
        self.assertEqual((doc.count('numPr'), doc.count('tbl'), doc.count('tr'), doc.count('footnoteReference')), (8, 1, 3, 2))
        text = ''.join(e.text or '' for e in doc.body.iter(w('t')))
        for symbol in ('#', '|', '[^', '**', '---', '- '):
            self.assertNotIn(symbol, text)

    def test_edits_inside_formatted_text_are_tracked(self):
        doc = self.check(SAMPLE, ('연구 보고', '연구 보고서'), ('굵은 말', '굵은 낱말'), ('나눈다', '가른다'),
                         ('작은 묶음', '작은 갈래'), ('비고', '참고'), ('빠르다', '빠름'), ('기계', '장비'))
        self.assertEqual((doc.count('tbl'), doc.count('footnoteReference'), doc.count('numPr')), (1, 2, 8))
        self.assertEqual(len(doc.parts['word/footnotes.xml'].findall(f'.//{w("del")}')), 1)

    def test_an_edit_over_several_blocks_keeps_the_formatting_when_the_lines_match(self):
        doc = self.check(SAMPLE, ('나눈다.\n   - 첫째 묶음', '가른다.\n   - 첫 묶음'), ('| 0.41 | 빠르다 |\n| 나 방식', '| 0.42 | 빠름 |\n| 나 방법'),
                         ('빠르다.[^1] 나 방식은', '빠르다고 본다.[^1] 나 방법은'))
        self.assertEqual((doc.count('tbl'), doc.count('footnoteReference'), doc.count('numPr')), (1, 2, 8))

    def test_numbers_continue_over_blank_lines_and_start_where_the_text_starts(self):
        doc = self.check('3. 셋째\n\n4. 넷째\n\n끝난다.\n\n1) 하나\n2) 둘')
        self.assertEqual(doc.count('numPr'), 4)

    def test_indented_text_under_an_item_stays_with_the_item(self):
        doc = Reader(export_docx_tracked(report('1. 하나\n   덧붙인 말\n2. 둘')))
        self.assertEqual(doc.accepted, '1. 하나\n덧붙인 말\n2. 둘')

    def test_long_table_repeats_its_header_and_keeps_rows_whole(self):
        rows = ''.join(f'| {i} | 값 {i} |\n' for i in range(60))
        doc = self.check('| 번호 | 값 |\n| --- | --- |\n' + rows + '\n끝.')
        self.assertEqual((doc.count('tblHeader'), doc.count('cantSplit')), (1, 61))

    def test_two_tables_do_not_merge_and_a_final_table_is_followed_by_a_paragraph(self):
        table = '| 가 | 나 |\n| --- | --- |\n| 1 | 2 |'
        body = Reader(export_docx_tracked(report(f'말[^a]\n\n{table}\n[^a]: 주\n{table}'))).body
        self.assertEqual([e.tag.split('}')[1] for e in body][-4:], ['tbl', 'p', 'tbl', 'p'])

    def test_windows_line_endings(self):
        doc = self.check(SAMPLE.replace('\n', '\r\n'), ('나눈다.\r\n   - 첫째', '가른다.\r\n   - 첫'))
        self.assertEqual((doc.count('tbl'), doc.count('numPr')), (1, 8))


class AccidentalSymbolTests(Base):
    def test_symbols_in_ordinary_text_stay_as_they_are(self):
        for text in (
            '#태그 하나와 #태그 둘', '# 1', '#### 넷째 단계', '# pip install a\n# pip install b', '제목\n===',
            '- 혼자 있는 줄', '- 5\n- 3.2', '-5도였다.\n-3도였다.', '1. 서론\n본문이다.\n2. 본론\n본문이다.', '1. 하나\n1. 둘',
            '01. 하나\n02. 둘', '---\n- - -\n***', '* p < .05, ** p < .01', '*p < .05, **p < .01, ***p < .001', '*p<.05,**p<.01,***p<.001',
            '2*3*4와 2**3**2', 'f(*args, **kwargs)', '*.py,*.js 파일', 'β = .52*, γ = .43*', r'\*별표\*', '_밑줄_과 snake_case_name',
            '`*코드*`와 `**코드**`', '$a*b*c$와 $x$', 'https://example.com/*a*/', '가 | 나 | 다', '| 가 | 나 |\n| 1 | 2 |', 'A || B\n--- 끝',
            '주석[^1]만 있다.', '[^1]: 본문만 있다.', '```\n# 주석\n- 가\n- 나\n| a | b |\n| - | - |\n```', '~~~\n**x**',
            '---\ntags:\n- 가\n- 나\n---\n본문', '$$\n- a\n- b\n$$', '> - 가\n> - 나', '    # 들여쓴 줄',
            '- 가\n  - 나\n    - 다\n      - 라',
        ):
            with self.subTest(text=text):
                self.assertPlain(Reader(export_docx_tracked(report(text))))
                self.assertEqual(Reader(export_docx_tracked(report(text))).accepted, text)

    def test_a_table_with_uneven_rows_stays_plain_and_says_so(self):
        self.assertPlain(self.check('| 가 | 나 |\n| --- | --- |\n| 1 | 2 | 3 |', notices=1))

    def test_unclear_footnotes_all_stay_plain_and_say_so(self):
        for text in ('가[^1] 나[^1] 다[^2]\n\n[^1]: 주\n[^2]: 주', '가[^1] 나[^2]\n\n[^1]: 주',
                     '가[^1]\n\n[^1]: 주\n[^1]: 주', '가[^1]\n\n[^1]: 주\n이어진 줄', '가[^1]\n\n[^1]: 주\n\n    이어진 문단',
                     '가[^3]\n\n[^3]: 주', '가[^2] 나[^1]\n\n[^1]: 주\n[^2]: 주', '가[^1] 나[^b]\n\n[^1]: 주\n[^b]: 주'):
            with self.subTest(text=text):
                self.assertPlain(self.check(text, notices=1))


class FictionTests(Base):
    STORY = '# 밤길\n\n- 어디 가?\n- 집에 가. **지금**.\n\n1. 첫째 날\n   - 안쪽 말\n2. 둘째 날\n\n* 별\n* 달\n\n| 가 | 나 |\n| --- | --- |\n| 1 | 2 |\n\n끝.[^1]\n\n[^1]: 주'

    def test_dialogue_dashes_stay_and_other_formatting_works(self):
        rep = report(self.STORY, ('집에 가', '집으로 가'))
        doc = Reader(export_docx(rep, genre='fiction')[0])
        for got, want in ((doc.accepted, rep['text']), (doc.rejected, self.STORY)):
            self.assertEqual(got, want.replace('   - 안쪽', '- 안쪽').replace('* 별\n* 달', '- 별\n- 달'))
        self.assertEqual((doc.count('numPr'), doc.count('tbl'), doc.count('footnoteReference'), doc.count('b')), (4, 1, 1, 1))
        self.assertIn('Heading1', doc.styles())
        self.assertEqual(Reader(export_docx(rep)[0]).count('numPr'), 7)

    def test_only_fiction_changes_dash_lists(self):
        for genre in (None, 'blog', 'essay', 'academic'):
            self.assertEqual(self.check('- 가\n- 나', genre=genre).count('numPr'), 2)
        self.assertPlain(self.check('- 가\n- 나', ('나', '너'), genre='fiction'))
        for bad in ('novel', 3, ''):
            with self.subTest(genre=bad), self.assertRaises(InputError):
                export_docx(report('가'), genre=bad)

    def test_command_and_screen_take_the_same_genre(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder) / 'r.json', Path(folder) / 'o.docx'
            source.write_text(json.dumps(report('- 가\n- 나'), ensure_ascii=False), encoding='utf-8')
            for extra, items in (([], 2), (['--genre', 'fiction'], 0)):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(['export', str(source), '--format', 'docx', '-o', str(target), '--force', *extra]), 0)
                self.assertEqual(Reader(target.read_bytes()).count('numPr'), items)
        server = ui.Server(0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for body, status, items in (({}, 200, 2), ({'genre': 'fiction'}, 200, 0), ({'genre': None}, 200, 2), ({'genre': 'novel'}, 400, None)):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
                connection.request('POST', '/api/export', json.dumps({'report': report('- 가\n- 나'), 'format': 'docx', **body}).encode(),
                                   {'Content-Type': 'application/json', 'X-ClearWrite-Token': server.token, 'Origin': server.origin})
                response = connection.getresponse()
                raw = response.read()
                connection.close()
                self.assertEqual(response.status, status, body)
                if items is not None:
                    self.assertEqual(Reader(raw).count('numPr'), items)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


class CrossReviewTests(Base):
    """Confirmed findings of the 2026-12-23 cross-review (reports/word-format/REPORT.md)."""

    def test_code_and_math_and_escapes_stay_literal(self):
        for text in ('~~~lang `옵션`\n# 코드\n- 가\n- 나\n~~~', '``a ` *말* b``', '$2 *x* 3$', r'**abc\** 뒤', r'*abc\* 뒤'):
            with self.subTest(text=text):
                self.assertPlain(self.check(text))

    def test_a_dollar_pair_in_inline_code_does_not_hide_what_follows(self):
        self.assertEqual(self.check('`$$` 사용법\n\n# 제목\n\n`$$` 예시').styles(), ['Heading1'])
        self.assertEqual(self.check('~~~a `b`\n~~~\n\n# 제목').styles(), ['Heading1'])

    def test_text_after_a_blank_line_belongs_to_the_item_it_lines_up_with(self):
        for text, left in (('- 상위\n  1. 하위\n\n   상위 문단\n- 다음', '440'), ('- 상위\n  1. 하위\n   이어진 줄\n- 다음', '880')):
            doc = Reader(export_docx_tracked(report(text)))
            with self.subTest(text=text):
                self.assertEqual([e.get(w('left')) for e in doc.body.iter(w('ind'))], [left])

    def test_edits_on_neighbouring_lines_keep_their_own_comment(self):
        doc = self.check('a\nb\r\n', ('a', 'A'), ('b', 'B'))
        for p, number in zip(doc.body.findall(w('p')), (1, 1)):
            self.assertEqual(len(p.findall(w('commentRangeStart'))), number)

    def test_segment_text_must_be_a_string(self):
        rep = {'applied_edits': [], 'text': '', 'before_segments': [{'text': []}], 'after_segments': [], 'changes': []}
        with self.assertRaises(InputError):
            export_docx(rep)

    def test_an_author_of_control_characters_only_gets_the_default_name(self):
        doc = Reader(export_docx_tracked(report('가', ('가', '나')), author='\0'))
        self.assertEqual(next(doc.body.iter(w('ins'))).get(w('author')), 'ClearWrite')


class LargeInputTests(unittest.TestCase):
    def test_many_edits_in_one_paragraph(self):
        text = '나' * 60000 + ' **가** ' + '다라 ' * 9000
        base = text.index('다')
        rep = report(text, *[('다', '마', base + 3 * n) for n in range(9000)])
        start = time.perf_counter()
        doc = Reader(export_docx(rep)[0])
        self.assertLess(time.perf_counter() - start, 8)
        self.assertEqual(doc.accepted, rep['text'])

    def test_large_reports_do_not_hang(self):
        # A report file may hold far more than the 12,000 characters the app sends to a model.
        for name, text in (('rows', '| 가 | 나 |\n| --- | --- |\n' + '| 1 | 2 |\n' * 6000), ('gap', '- 1' + ' ' * 80000 + 'x'),
                           ('lists', '- 가\n  - 나\n' * 3000), ('deep', '\n'.join('  ' * n + '- 가' for n in range(400)))):
            with self.subTest(name=name):
                start = time.perf_counter()
                export_docx(report(text))
                self.assertLess(time.perf_counter() - start, 8)


class UnsafeEditTests(Base):
    def test_named_footnotes_get_numbers(self):
        doc = Reader(export_docx_tracked(report('가[^나무] 나[^물]\n\n[^물]: 둘째 주\n[^나무]: 첫 주')))
        self.assertEqual(doc.accepted, '가[^1] 나[^2]\n\n[^1]: 첫 주\n[^2]: 둘째 주')

    def test_a_change_to_the_table_shape_leaves_only_that_table_plain(self):
        for edit in (('| 가 방식 | 0.41 | 빠르다 |\n', ''), ('| 0.41 |', '| 0.41 | 0.42 |'), ('| :---: |', '| --- |'),
                     ('0.41 | 빠르다', '0.41, 빠르다')):
            with self.subTest(edit=edit):
                doc = self.check(SAMPLE, edit, notices=1)
                self.assertEqual((doc.count('tbl'), doc.count('numPr'), doc.count('footnoteReference')), (0, 8, 2))

    def test_a_change_to_list_items_leaves_only_that_list_plain(self):
        for edit in (('2. 자료를 나눈다.\n', ''), ('자료를 나눈다.', '자료를 본다.\n   자료를 나눈다.'), ('3. 결과', '4. 결과')):
            with self.subTest(edit=edit):
                doc = self.check(SAMPLE, edit, notices=1)
                self.assertEqual((doc.count('numPr'), doc.count('tbl')), (2, 1))

    def test_a_change_to_a_heading_mark_or_a_footnote_mark(self):
        doc = self.check(SAMPLE, ('## 방법', '### 방법'), notices=1)
        self.assertEqual([s for s in doc.styles() if s.startswith('Heading')], ['Heading1', 'Heading3'])
        for edit in (('빠르다.[^1]', '빠르다.'), ('[^1] 나 방식은 느리다.[^2]', '[^2] 나 방식은 느리다.[^1]'), ('[^2]: 두', '[^2]:  두')):
            with self.subTest(edit=edit):
                self.assertEqual(self.check(SAMPLE, edit, notices=1).count('footnoteReference'), 0)

    def test_joining_and_splitting_paragraphs(self):
        self.check('첫 문단이다.\n\n둘째 문단이다.\n\n셋째.', ('이다.\n\n둘째', '이고 둘째'), ('셋째', '셋째\n\n넷째'))

    def test_removed_bold_marks_are_shown_as_a_change(self):
        doc = self.check('이것은 **중요한** 말이다.', ('**중요한**', '중요한'))
        self.assertEqual(doc.count('b'), 0)

    def test_marks_created_by_an_edit_do_not_format_the_original(self):
        self.assertPlain(self.check('제목\n\n가\n나', ('제목', '# 제목'), notices=1))
        self.assertEqual(self.check(SAMPLE, ('첫 문단은', '```\n첫 문단은'), notices=4).count('tbl'), 0)


class RandomEditTests(Base):
    WORDS = ['연구', '값 3', 'A', '**굵게**', '*말*', '이다.', '12.5%', 'x*y', '`#`', '한글']
    CHOPS = ['', ' ', '\n', '\n\n', '|', '- ', '# ', '**', '*', '낱말', '| 가 | 나 |', '\n- 새', '1. ', '```', '[^1]', '  ', '\n| --- | --- |\n']

    def document(self, rng):
        text = lambda n=3: ' '.join(rng.choice(self.WORDS) for _ in range(rng.randint(1, n)))
        blocks, notes = [], 0
        for _ in range(rng.randint(2, 6)):
            kind = rng.randrange(6)
            if kind == 0:
                blocks.append('#' * rng.randint(1, 3) + ' 제목 ' + text())
            elif kind == 1:
                blocks.append('\n'.join(['- 가 ' + text(), '  1. 나 ' + text(), '  2. 다', '- 라 ' + text()]))
            elif kind == 2:
                first = rng.randint(1, 11)
                blocks.append('\n'.join(f'{first + i}. 항목 {text()}' for i in range(rng.randint(2, 4))))
            elif kind == 3:
                cols = rng.randint(2, 4)
                row = lambda: '| ' + ' | '.join(text(2) for _ in range(cols)) + ' |'
                blocks.append('\n'.join([row(), '| ' + ' | '.join(rng.choice(['---', ':---:', '---:']) for _ in range(cols)) + ' |',
                                         *(row() for _ in range(rng.randint(1, 3)))]))
            else:
                notes += 1
                blocks.append(f'문단 {text()}[^{notes}] {text()}')
        blocks.append('마지막 문단.' if not notes else '\n'.join(f'[^{i}]: 주 {text()}' for i in range(1, notes + 1)))
        return ('\n\n').join(blocks)

    def test_accept_and_reject_always_give_the_exact_texts(self):
        structured = 0
        for seed in range(1500):
            rng = random.Random(seed)
            text = self.document(rng)
            if seed % 3 == 0:
                text = text.replace('\n', '\r\n')
            cuts = sorted(rng.sample(range(len(text) + 1), 2 * rng.randint(0, 3)))
            if rng.random() < .5:  # half of the runs use short edits, which usually keep the structure
                cuts = [c for a in cuts[::2] for c in (a, min(len(text), a + 2))]
                cuts = [c for i in range(0, len(cuts), 2) if i == 0 or cuts[i] >= cuts[i - 1] for c in cuts[i:i + 2]]
            edits = [(text[a:b], rng.choice(self.CHOPS) + rng.choice(['', text[a:b], '말']), a) for a, b in zip(cuts[::2], cuts[1::2])]
            edits = [e for i, e in enumerate(edits) if i == 0 or e[2] >= edits[i - 1][2] + len(edits[i - 1][0])]
            rep = report(text, *edits)
            raw, _ = export_docx(rep)
            doc = Reader(raw)
            with self.subTest(seed=seed):
                self.assertEqual(doc.rejected, lf(text))
                self.assertEqual(doc.accepted, lf(rep['text']))
                self.assertEqual(doc.count('commentReference'), len(edits))
                self.assertEqual(doc.count('commentRangeStart'), len(edits))
            structured += bool(edits) and doc.count('tbl') + doc.count('numPr') + doc.count('pStyle') > 0
        self.assertGreater(structured, 500)  # the check would be empty if everything fell back to plain text


class OutputTests(unittest.TestCase):
    def test_academic_examples(self):
        expected = {'03_retrieval_eval': (1, 5, 1), '04_market_history': (0, 0, 2), '05_walking_program': (0, 3, 0)}
        for path in sorted((ROOT / 'examples/academic').glob('0*.md')):
            text = path.read_text(encoding='utf-8')
            doc = Reader(export_docx_tracked(report(text)))
            with self.subTest(name=path.stem):
                self.assertNotIn('# ', ''.join(e.text or '' for e in doc.body.iter(w('t'))))
                if path.stem in expected:
                    self.assertEqual((doc.count('tbl'), doc.count('numPr'), doc.count('footnoteReference')), expected[path.stem])

    def test_every_part_is_declared_and_ids_are_unique(self):
        raw = export_docx_tracked(report(SAMPLE, ('굵은', '두꺼운'), ('기계', '장비')))
        doc = Reader(raw)
        declared = {e.get('PartName') for e in doc.parts['[Content_Types].xml'] if e.get('PartName')}
        self.assertEqual(declared, {'/' + n for n in doc.parts if n.startswith('word/') and not n.endswith('.rels')})
        targets = {'word/' + e.get('Target') for e in doc.parts['word/_rels/document.xml.rels']}
        self.assertEqual(targets, {n for n in doc.parts if n.startswith('word/') and not n.endswith('.rels')} - {'word/document.xml'})
        ids = [e.get(w('id')) for part in ('word/document.xml', 'word/footnotes.xml', 'word/comments.xml')
               for e in doc.parts[part].iter() if e.tag in (w('ins'), w('del'), w('comment'))]
        self.assertEqual(len(ids), len(set(ids)))
        styles = {s.get(w('styleId')) for s in doc.parts['word/styles.xml'].iter(w('style'))}
        used = {e.get(w('val')) for part in ('word/document.xml', 'word/footnotes.xml') for e in doc.parts[part].iter()
                if e.tag in (w('pStyle'), w('rStyle'), w('tblStyle'))}
        self.assertLessEqual(used, styles)

    def test_cli_tells_why_a_table_stayed_plain(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder) / 'r.json', Path(folder) / 'o.docx'
            for edit, told in ((('| 0.41 |', '| 0.41 | 0.42 |'), True), (('굵은', '두꺼운'), False)):
                source.write_text(json.dumps(report(SAMPLE, edit), ensure_ascii=False), encoding='utf-8')
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['export', str(source), '--format', 'docx', '-o', str(target), '--force']), 0)
                self.assertEqual('표' in err.getvalue(), told, err.getvalue())

    def test_the_screen_gets_the_same_reason(self):
        handler = ui.Handler.__new__(ui.Handler)
        sent, handler.wfile = {}, io.BytesIO()
        handler.send_response = lambda code: None
        handler.end_headers = lambda: None
        handler.send_header = sent.__setitem__
        handler.send_bytes(200, b'x', content_type='a/b', filename='f', notice='표 1개')
        self.assertEqual(unquote(sent['X-ClearWrite-Notice']), '표 1개')
        self.assertTrue(sent['X-ClearWrite-Notice'].isascii())


if __name__ == '__main__':
    unittest.main()
