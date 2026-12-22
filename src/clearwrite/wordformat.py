"""Find the Markdown marks that Word export may draw as real formatting, and line them up with the edits.

Pure text in, plain data out; the .docx itself is written by export.py. Two rules come before any formatting:

1. Accepting every change must give the edited text and rejecting every change the source. Source and edited
   text are therefore read separately, and a mark is only turned into formatting when it is the same in both.
2. Marks that may be ordinary text (`2*3*4`, `#태그`, a single `- ` line) are left as they are.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

MAX_LIST_LEVELS = 3
MAX_COLUMNS = 63  # Word's limit

HEADING_RE = re.compile(r"(#{1,3})[ \t]+(?=\S)")
RULE_LINE_RE = re.compile(r"[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$")
ITEM_RE = re.compile(r"[ \t]*([-*+]|(?:0|[1-9]\d{0,2})[.)])[ \t]{1,4}(?=\S)")
NUMBER_ONLY_RE = re.compile(r"[+\-−]?[\d.,]+\s*[%‰°℃]?$")  # for text without trailing space
NOTE_RE = re.compile(r"\[\^([^\]\s]{1,64})\]:[ \t]+(?=\S)")
FENCE_RE = re.compile(r"[ \t]*(`{3,}|~{3,})(.*)$")
TOKEN_RE = re.compile(
    # Code, math, addresses and escaped marks are stepped over.
    r"(?<!`)(?P<ticks>`{1,3})(?!`).{1,500}?(?<!`)(?P=ticks)(?!`)|\$(?![\s\d])(?:\\.|[^$\\]){1,500}(?<!\s)\$"
    # `$2 x 3$` may be math or two prices. Stepping over it is safe unless it holds a footnote mark.
    r"|\$(?=\d)(?:\\.|(?!\[\^)[^$\\]){1,500}(?<!\s)\$|\\\(.{1,500}?\\\)|https?://\S+|\]\([^)]{0,500}\)|\\."
    r"|\[\^(?P<ref>[^\]\s]{1,64})\]"
    r"|(?<![\\*0-9A-Za-z])\*\*(?P<bold>(?=[^\s*])[^*]*[^\s*\\])\*\*(?![*0-9A-Za-z])"
    r"|(?<![\\*\w])\*(?P<italic>(?=[\w\"'“‘(「『《])[^*]*[\w\"'”’)」』》%?!.])\*(?![*0-9A-Za-z])"
)


@dataclass
class Line:
    """One line: which block it belongs to and which columns hold visible text."""
    text: str
    kind: str = "plain"  # plain, heading, item, more (text under an item), row, rule, note
    group: int = -1
    level: int = 0
    fields: list[tuple[int, int]] = field(default_factory=list)
    literal: bool = False
    key: Any = None  # item: its list; note: its label; rule: column alignments


@dataclass
class Span:
    """Text with one look. `ref` names the footnote mark that stands right before it."""
    start: int
    end: int
    bold: bool = False
    italic: bool = False
    ref: str | None = None


@dataclass
class Piece:
    kind: str  # same, del, ins
    text: str
    edits: tuple[int, ...] = ()


@dataclass
class Row:
    """Lines src0..src1 of the source that stand where lines new0..new1 of the edited text stand."""
    src0: int
    new0: int
    src1: int = 0
    new1: int = 0
    parts: list[tuple[str, str, tuple[int, ...] | None]] = field(default_factory=list)
    line: Line | None = None  # set when the line keeps its block formatting
    fields: list[list[tuple[Span, list[Piece]]]] | None = None  # None: write `parts` as they are

    @property
    def single(self) -> bool:
        return self.src0 == self.src1 and self.new0 == self.new1


def lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _width(line: str) -> int:
    lead = line[:len(line) - len(line.lstrip(" \t"))].expandtabs(4)
    return len(lead)


def _literal_lines(lines: list[str]) -> list[bool]:
    """Front matter, fenced code (closed or not) and closed math blocks."""
    out = [False] * len(lines)
    start = 0
    if lines and lines[0].strip() == "---":
        end = next((i for i, x in enumerate(lines) if i and x.strip() in {"---", "..."}), None)
        if end is not None:
            out[:end + 1] = [True] * (end + 1)
            start = end + 1
    last: dict[str, int] = {}
    bare = [re.sub(r"`[^`]*`", "", line) if "`" in line else line for line in lines]
    for i, line in enumerate(bare):
        for closer in re.findall(r"\$\$|\\\]|\\end\{[^}]{1,40}\}", line):
            last[closer] = i
    fence = closer = ""
    for i in range(start, len(lines)):
        line = lines[i]
        mark = FENCE_RE.match(line)
        if fence:
            out[i] = True
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
        elif closer:
            out[i] = True
            if closer in bare[i]:
                closer = ""
        elif mark and (mark[1][0] == "~" or "`" not in mark[2]):
            fence, out[i] = mark[1], True
        else:
            line = bare[i]
            begin = re.match(r"\s*\\begin\{([^}]{1,40})\}", line)
            want = ("$$" if line.count("$$") % 2 else "\\]" if line.lstrip().startswith("\\[") else
                    f"\\end{{{begin[1]}}}" if begin else "")
            if want and (want == "$$" or want not in line) and last.get(want, -1) > i:
                closer, out[i] = want, True
    return out


def _cells(line: str) -> list[tuple[int, int]] | None:
    """Trimmed columns of each cell, or None when the line holds no cell border."""
    bars = [m.start() for m in re.finditer(r"\\.|\|", line) if m[0] == "|"]
    if not bars:
        return None
    edges = [-1, *bars, len(line)]
    cells = []
    for a, b in zip(edges, edges[1:]):
        a += 1
        body = line[a:b]
        lead = len(body) - len(body.lstrip())
        cells.append((a + lead, a + max(lead, len(body.rstrip()))) if body.strip() else (min(a + 1, b), min(a + 1, b)))
    if not line[:bars[0]].strip():
        cells = cells[1:]
    if len(cells) and not line[bars[-1] + 1:].strip():
        cells = cells[:-1]
    return cells


class Blocks:
    """The block structure of one text. In fiction a `- ` line is dialogue, so `dash_lists` is off there."""

    def __init__(self, text: str, *, dash_lists: bool = True) -> None:
        self.dash_lists = dash_lists
        self.lines = [Line(x) for x in text.split("\n")]
        self.groups: list[tuple[str, list[int]]] = []
        self.uneven_tables = 0
        texts = [x.text for x in self.lines]
        for line, literal in zip(self.lines, _literal_lines(texts)):
            line.literal = literal
        i = 0
        while i < len(self.lines):
            line = self.lines[i]
            if line.literal or not line.text.strip():
                i += 1
            elif (end := self._table(i)) or (end := self._list(i)):
                i = end
            else:
                self._heading(i)
                note = NOTE_RE.match(line.text)
                if note:
                    self._mark("note", [i])
                    line.fields, line.key = [(note.end(), len(line.text))], note[1]
                i += 1
        for line in self.lines:
            if line.kind == "plain":
                line.fields = [(0, len(line.text))]

    def _mark(self, kind: str, indexes: list[int]) -> None:
        for i in indexes:
            self.lines[i].kind, self.lines[i].group = kind, len(self.groups)
        self.groups.append((kind, indexes))

    def _heading(self, i: int) -> None:
        line = self.lines[i]
        mark = HEADING_RE.match(line.text)
        if not mark:
            return
        body = line.text[mark.end():]
        if NUMBER_ONLY_RE.match(body.rstrip()) or re.search(r"[ \t]#+[ \t]*$", body):
            return
        for near in (i - 1, i + 1):  # `# a` above `# b` is how comments look, not titles
            if 0 <= near < len(self.lines) and not self.lines[near].literal:
                other = HEADING_RE.match(self.lines[near].text)
                if other and other[1] == mark[1]:
                    return
        self._mark("heading", [i])
        line.level, line.fields = len(mark[1]), [(mark.end(), len(line.text))]

    def _table(self, i: int) -> int:
        if i + 1 >= len(self.lines) or self.lines[i + 1].literal:
            return 0
        head, rule = self.lines[i].text, self.lines[i + 1].text
        columns, rules = _cells(head), _cells(rule)
        if not columns or not rules or _width(head) > 3 or _width(rule) > 3 or ITEM_RE.match(head):
            return 0
        marks = [rule[a:b] for a, b in rules]
        if not all(re.fullmatch(r":?-+:?", m) for m in marks):
            return 0
        end = i + 2
        while end < len(self.lines) and not self.lines[end].literal and _cells(self.lines[end].text) is not None:
            end += 1
        rows = [_cells(self.lines[n].text) or [] for n in range(i, end)]
        outer = {self.lines[n].text.lstrip().startswith("|") for n in range(i, end)}
        if len({len(r) for r in rows}) != 1 or len(outer) != 1 or not (len(columns) > 1 or outer == {True}) \
                or len(columns) > MAX_COLUMNS:
            self.uneven_tables += 1
            return end
        self._mark("row", list(range(i, end)))
        for n, cells in zip(range(i, end), rows):
            self.lines[n].fields = cells
        rule_line = self.lines[i + 1]
        rule_line.kind, rule_line.fields = "rule", []
        rule_line.key = [("center" if m[-1] == ":" else "left") if m[0] == ":" else ("right" if m[-1] == ":" else None)
                         for m in marks]
        return end

    def _list(self, i: int) -> int:
        """Read a whole list; give it formatting only when nothing about it is unclear."""
        found: list[tuple[int, Line]] = []
        stack: list[dict[str, Any]] = []
        clear, items, n, text_width = True, 0, i, 0
        while n < len(self.lines):
            text = self.lines[n].text
            width = _width(text)
            if not text.strip() or (self.lines[n].literal and stack and width >= 2):
                n += 1
                continue
            if self.lines[n].literal:
                break
            mark = None if RULE_LINE_RE.match(text) else ITEM_RE.match(text)
            if mark and mark[1] == "-" and not self.dash_lists:
                mark = None
            if not mark:
                if not stack or not stack[0]["indent"] + 2 <= width < text_width + 4:
                    break
                # After a blank line the indent says which item the text belongs to; otherwise it runs on.
                level = len(stack) - 1
                if not self.lines[n - 1].text.strip():
                    level = max([k for k, s in enumerate(stack) if s["text"] <= width], default=0)
                found.append((n, Line(text, "more", level=level, fields=[(len(text) - len(text.lstrip()), len(text))])))
                n += 1
                continue
            number = int(mark[1][:-1]) if mark[1][-1] in ".)" else None
            style = mark[1][-1]
            while len(stack) > 1 and width < stack[-1]["indent"]:
                stack.pop()
            top = stack[-1] if stack else None
            if top is None:
                if width > 3:
                    return 0
            elif width < top["indent"] or (len(stack) == 1 and width == top["indent"] and style != top["style"]):
                break  # another list starts here
            if top and width == top["indent"] and style == top["style"]:
                clear &= number is None or number == top["number"] + 1
                top["number"] = number
            else:
                if top and width == top["indent"]:
                    stack.pop()
                elif top and width < top["indent"] + 2:
                    clear = False
                stack.append({"indent": width, "style": style, "number": number,
                              "key": (n, number, style)})
            body = text[mark.end():]
            clear &= len(stack) <= MAX_LIST_LEVELS and not (number is None and NUMBER_ONLY_RE.match(body.rstrip())) \
                and not (style == "+" and body[0].isdigit())
            found.append((n, Line(text, "item", level=len(stack) - 1, fields=[(mark.end(), len(text))], key=stack[-1]["key"])))
            items += 1
            text_width = stack[-1]["text"] = width + len(text[:mark.end()].lstrip().expandtabs(4))
            n += 1
        if not found:
            return 0
        if clear and items > 1:
            for index, line in found:
                self.lines[index] = line
            kinds = [line.kind for _, line in found]
            self._mark("item", [index for index, _ in found])
            for (index, _), kind in zip(found, kinds):
                self.lines[index].kind = kind
        return found[-1][0] + 1

    def footnotes(self) -> tuple[str, list[str]]:
        """'none', 'paired' (Word can number them without changing anything) or 'unclear', and the marks in order."""
        notes = [i for i, x in enumerate(self.lines) if x.kind == "note"]
        labels = [self.lines[i].key for i in notes]
        in_notes: list[str] = []
        refs: list[str] = []
        for line in self.lines:
            for a, b in line.fields:
                (in_notes if line.kind == "note" else refs).extend(
                    s.ref for s in spans(line, a, b, emphasis=False, footnotes=True) if s.ref)
        if not labels or not refs:
            return "none", []
        for i in notes:
            after = i + 1
            if after < len(self.lines) and self.lines[after].text.strip() and self.lines[after].kind not in {"note", "row"}:
                return "unclear", refs
            while after < len(self.lines) and not self.lines[after].text.strip():
                after += 1
            if after < len(self.lines) and _width(self.lines[after].text) >= 2:
                return "unclear", refs
        # Word numbers footnotes itself, so numbers in the text must already run 1, 2, 3. Names have no number to keep.
        same_numbers = not any(x.isdigit() for x in refs) or refs == [str(n + 1) for n in range(len(refs))]
        paired = not in_notes and len(set(refs)) == len(refs) and sorted(refs) == sorted(labels) and same_numbers
        return ("paired" if paired else "unclear"), refs


def spans(line: Line, start: int, end: int, *, emphasis: bool, footnotes: bool) -> list[Span]:
    """Split a field at bold, italic and footnote marks. The marks themselves are in no span."""
    out = [Span(start, end)]
    if line.literal:
        return out

    def walk(a: int, b: int, bold: bool, italic: bool) -> None:
        for m in TOKEN_RE.finditer(line.text[a:b]):
            look = "bold" if m["bold"] is not None else "italic" if m["italic"] is not None else None
            if m["ref"] is not None and footnotes:
                out[-1].end = a + m.start()
                out.append(Span(a + m.end(), b, bold, italic, m["ref"]))
            elif look and emphasis:
                x, y = a + m.start(look), a + m.end(look)
                out[-1].end = a + m.start()
                out.append(Span(x, y, look == "bold", look == "italic"))
                walk(x, y, look == "bold", look == "italic")
                out.append(Span(a + m.end(), b, bold, italic))
            elif look:  # emphasis is off here, but a footnote mark inside still counts
                walk(a + m.start(look), a + m.end(look), bold, italic)
                out[-1].end = b

    walk(start, end, False, False)
    return out


def _frame(text: str, fields: list[list[Span]]) -> list[Any]:
    """Everything on the line that is not visible text. It must be the same before and after the edits."""
    out: list[Any] = []
    cursor = 0
    for group in fields:
        for s in group:
            out.append((text[cursor:s.start], s.bold, s.italic, s.ref))
            cursor = s.end
        out.append(None)
    return [*out, text[cursor:]]


def _match(row: Row, src: Line, new: Line, *, footnotes: bool) -> list[list[tuple[Span, list[Piece]]]] | None:
    """The tracked pieces of each field, or None when the marks differ or text would be lost."""
    if (src.kind, src.level, len(src.fields)) != (new.kind, new.level, len(new.fields)) or src.literal != new.literal:
        return None
    windows, a, x = [], 0, 0
    for before, after, edits in row.parts:
        if edits is not None:
            windows.append((a, a + len(before), x, x + len(after), edits))
        a, x = a + len(before), x + len(after)
    for emphasis in (True, False):
        old_fields = [spans(src, *f, emphasis=emphasis, footnotes=footnotes) for f in src.fields]
        new_fields = [spans(new, *f, emphasis=emphasis, footnotes=footnotes) for f in new.fields]
        if _frame(src.text, old_fields) != _frame(new.text, new_fields):
            continue
        out = []
        for olds, news in zip(old_fields, new_fields):
            cells = []
            for o, n in zip(olds, news):
                pieces = _pieces(src.text, o, new.text, n, windows)
                if pieces is None:
                    break
                cells.append((o, pieces))
            if len(cells) < len(olds):
                break
            out.append(cells)
        if len(out) == len(old_fields):
            return out
    return None


def _pieces(old: str, o: Span, new: str, n: Span, windows: list[tuple[int, int, int, int, tuple[int, ...]]]) -> list[Piece] | None:
    out: list[Piece] = []
    p, q = o.start, n.start
    for a, b, x, y, edits in windows:
        if a > o.end and x > n.end:
            break
        a, b = (min(max(v, p), o.end) for v in (a, b))
        x, y = (min(max(v, q), n.end) for v in (x, y))
        if a == b and x == y:
            continue
        if old[p:a] != new[q:x]:
            return None
        if a > p:
            out.append(Piece("same", old[p:a]))
        if old[a:b] == new[x:y]:
            out.append(Piece("same", old[a:b], edits))
        else:
            out += [Piece(kind, t, edits) for kind, t in (("del", old[a:b]), ("ins", new[x:y])) if t]
        p, q = b, y
    if old[p:o.end] != new[q:n.end]:
        return None
    if p < o.end:
        out.append(Piece("same", old[p:o.end]))
    return out


def _lf_edits(source: str, edits: list[dict[str, Any]]) -> list[tuple[int, int, str, tuple[int, ...]]]:
    """Edits as (start, end, replacement, numbers) on the source with LF line ends.

    An edit border can fall between \\r and \\n. Such an edit is widened to the whole line end first, so that the
    line end is counted once in the source and once in the edited text.
    """
    if "\r" not in source and not any("\r" in e["replacement"] for e in edits):
        return [(e["start"], e["end"], e["replacement"], (i,)) for i, e in enumerate(edits)]
    clusters: list[list[Any]] = []
    for i, e in enumerate(edits):
        touching = bool(clusters) and e["start"] <= clusters[-1][1]
        before_end = source[e["end"] - 1:e["end"]] + (e["replacement"] or source[max(0, e["start"] - 1):e["start"]])[-1:]
        lo = e["start"] - (source[max(0, e["start"] - 1):e["start"]] == "\r")
        hi = e["end"] + (source[e["end"]:e["end"] + 1] == "\n" and ("\r" in before_end or touching))
        if touching or clusters and lo < clusters[-1][1]:
            clusters[-1][1] = max(hi, clusters[-1][1])
            clusters[-1][2].append(i)
        else:
            clusters.append([lo, hi, [i]])
    out, cursor, position = [], 0, 0
    for lo, hi, members in clusters:
        text, at = [], lo
        for i in members:
            text += [source[at:edits[i]["start"]], edits[i]["replacement"]]
            at = edits[i]["end"]
        old, new = lf(source[lo:hi]), lf("".join(text) + source[at:hi])
        start = position + len(lf(source[cursor:lo]))
        cursor, position = hi, start + len(old)
        head = 0
        while old[head:head + 1] == new[head:head + 1] == "\n":
            head += 1
        tail = 0
        while min(len(old), len(new)) - head > tail and old[-1 - tail] == new[-1 - tail] == "\n":
            tail += 1
        out.append((start + head, position - tail, new[head:len(new) - tail], tuple(members)))
    return out


def _rows(source: str, edits: list[tuple[int, int, str, tuple[int, ...]]]) -> tuple[str, list[Row]]:
    """The edited text and the lines of both texts side by side."""
    rows = [Row(0, 0)]
    edited: list[str] = []

    def newline() -> None:
        last = rows[-1]
        rows.append(Row(last.src1 + 1, last.new1 + 1, last.src1 + 1, last.new1 + 1))

    def same(text: str) -> None:
        edited.append(text)
        for n, part in enumerate(text.split("\n")):
            if n:
                newline()
            if part:
                rows[-1].parts.append((part, part, None))

    cursor = 0
    for start, end, replacement, numbers in edits:
        same(source[cursor:start])
        old, new = source[start:end].split("\n"), replacement.split("\n")
        edited.append(replacement)
        if len(old) == len(new):
            for n, (a, b) in enumerate(zip(old, new)):
                if n:
                    newline()
                rows[-1].parts.append((a, b, numbers))
        else:
            rows[-1].parts.append((source[start:end], replacement, numbers))
            rows[-1].src1 += len(old) - 1
            rows[-1].new1 += len(new) - 1
        cursor = end
    same(source[cursor:])
    return "".join(edited), rows


NAMES = {"heading": "제목", "item": "목록", "row": "표"}


def layout(source: str, edits: list[dict[str, Any]], *, dash_lists: bool = True) -> tuple[list[Row], list[str]]:
    """Rows ready to be written, and what the user should know about marks that were left as they are.

    `edits` must be sorted, must not overlap and must match the source.
    """
    changes = _lf_edits(source, edits)
    source = lf(source)
    edited, rows = _rows(source, changes)
    old, new = (Blocks(text, dash_lists=dash_lists) for text in (source, edited))
    notices = []
    (old_state, old_refs), (new_state, new_refs) = old.footnotes(), new.footnotes()
    footnotes = old_state == new_state == "paired" and old_refs == new_refs
    broken = _apply(rows, old, new, footnotes=footnotes)
    if footnotes and broken.pop("note", 0):
        footnotes = False
        broken = _apply(rows, old, new, footnotes=False)
        old_state = "changed"
    broken.pop("note", None)
    for kind, count in broken.items():
        notices.append(f"수정하면서 모양이 달라진 {NAMES[kind]} {count}개는 Word 서식으로 바꾸지 않고 기호 그대로 두었습니다.")
    if old.uneven_tables:
        notices.append(f"줄마다 칸 수가 다른 표 {old.uneven_tables}개는 Word 표로 바꾸지 않고 기호 그대로 두었습니다.")
    if not footnotes and old_state == "unclear":
        notices.append("각주 표시와 본문이 하나씩 짝이 맞지 않거나, 본문이 여러 줄이거나, 번호가 1부터 차례대로가 아니어서 각주는 모두 기호 그대로 두었습니다.")
    elif not footnotes and (old_state != "none" or new_state != "none"):
        notices.append("수정하면서 각주 표시나 각주 줄이 달라져서, 각주는 모두 기호 그대로 두었습니다.")
    return rows, notices


def _apply(rows: list[Row], old: Blocks, new: Blocks, *, footnotes: bool) -> dict[str, int]:
    """Fill in `line` and `fields` of every row. Returns how many blocks of each kind had to stay plain."""
    partner: dict[int, int] = {}
    where: dict[int, Row] = {}
    for row in rows:
        row.line = row.fields = None
        if row.single:
            partner[row.src0], where[row.src0] = row.new0, row
            row.fields = _match(row, old.lines[row.src0], new.lines[row.new0], footnotes=footnotes)
    kept_new = set()
    lost: dict[str, int] = {}
    for kind, indexes in old.groups:
        if kind == "note" and not footnotes:
            continue
        there = new.lines[partner[indexes[0]]].group if indexes[0] in partner else -1
        if (there >= 0 and there not in kept_new and all(i in where and where[i].fields is not None for i in indexes)
                and new.groups[there][1] == [partner[i] for i in indexes]):
            kept_new.add(there)
            for i in indexes:
                where[i].line = old.lines[i]
        else:
            lost[kind] = lost.get(kind, 0) + 1
    extra: dict[str, int] = {}
    for g, (kind, _) in enumerate(new.groups):
        if g not in kept_new and (kind != "note" or footnotes):
            extra[kind] = extra.get(kind, 0) + 1
    for row in rows:
        if row.line is None and row.single:
            a, b = old.lines[row.src0], new.lines[row.new0]
            if (a.kind, b.kind) != ("plain", "plain"):
                # The block marks become visible text, so read the whole line as ordinary text.
                a, b = (Line(x.text, fields=[(0, len(x.text))], literal=x.literal) for x in (a, b))
                row.fields = _match(row, a, b, footnotes=footnotes)
    if footnotes:
        written = sum(s.ref is not None for row in rows for cells in row.fields or [] for s, _ in cells)
        if written != len(old.footnotes()[1]):
            lost["note"] = lost.get("note", 0) + 1
    return {kind: max(lost.get(kind, 0), extra.get(kind, 0)) for kind in {**lost, **extra}}
