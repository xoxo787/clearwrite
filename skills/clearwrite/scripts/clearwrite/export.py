"""Zero-dependency exports: standalone HTML proofreading sheet and Word DOCX tracked changes.

Uses only Python's standard library (html, io, xml.etree.ElementTree, zipfile).
All user prose and report metadata are strictly escaped; no external fonts, scripts, or network calls.
"""
from __future__ import annotations

from datetime import datetime, timezone
import html
import io
from itertools import islice, takewhile
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from . import __version__
from .comparison import comparison
from .core import InputError
from .disclosure import build_disclosure, finite_rate
from .revive import GENRES
from .wordformat import Piece, Row, Span, layout, lf

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ET.register_namespace("w", W_NS)
ET.register_namespace("r", R_NS)


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def _xml_safe(text: str) -> str:
    """Strip any characters disallowed in XML 1.0 while keeping normal whitespace/Unicode."""
    return "".join(
        ch for ch in text
        if ch in "\t\n\r" or 0x20 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD or ord(ch) >= 0x10000
    )


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _optional(data: dict[str, Any], key: str, kind: type, default: Any) -> Any:
    """Missing or null keeps the default; any other wrong type is an input error, never silently emptied."""
    value = data.get(key)
    if value is None:
        return default
    if not isinstance(value, kind):
        raise InputError(f"리포트의 {key} 형식이 올바르지 않습니다.")
    return value


def _initials(name: str) -> str:
    words = [w for w in name.strip().split() if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()[:4]
    if words:
        caps = "".join(ch for ch in words[0] if ch.isupper())
        if len(caps) >= 2:
            return caps[:4]
        return words[0][:2].upper()
    return "CW"


def _resolve_source_and_comparison(report: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if not isinstance(report, dict) or "applied_edits" not in report or "text" not in report:
        raise InputError("유효한 ClearWrite 검수 리포트가 아닙니다.")
    if not isinstance(report["applied_edits"], list) or not isinstance(report["text"], str):
        raise InputError("리포트의 applied_edits 또는 text 형식이 올바르지 않습니다.")
    if "before_segments" in report and "after_segments" in report and "changes" in report:
        if not (isinstance(report["before_segments"], list)
                and isinstance(report["after_segments"], list)
                and isinstance(report["changes"], list)):
            raise InputError("리포트의 비교 세그먼트 형식이 올바르지 않습니다.")
        raw_source = report.get("source_text")
        if raw_source is not None and not isinstance(raw_source, str):
            raise InputError("리포트의 source_text는 문자열이어야 합니다.")
        if raw_source is not None:
            return raw_source, report
        parts: list[str] = []
        for seg in report["before_segments"]:
            if not isinstance(seg, dict):
                raise InputError("리포트 세그먼트 항목이 올바르지 않습니다.")
            if not isinstance(seg.get("text"), (str, type(None))):
                raise InputError("리포트 세그먼트의 text는 문자열이어야 합니다.")
            parts.append(seg.get("text") or "")
        return "".join(parts), report
    source_text = report.get("source_text")
    if not isinstance(source_text, str):
        raise InputError("리포트에 원문(source_text, 또는 before_segments·after_segments·changes)이 없어 내보낼 수 없습니다.")
    enriched = {**report, **comparison(source_text, report)}
    return source_text, enriched


def _render_segments_html(segments: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for part in segments:
        if not isinstance(part, dict):
            raise InputError("리포트 세그먼트 항목이 올바르지 않습니다.")
        text = _esc(part.get("text", ""))
        kind = part.get("kind", "same")
        cid = part.get("change_id")
        cid_esc = _esc(cid)
        if cid is None or kind == "same":
            parts.append(text)
        elif kind == "deletion_marker":
            parts.append(f'<span class="marker del" title="수정 #{cid_esc} 삭제 위치">[삭제 #{cid_esc}]</span>')
        elif kind == "insertion_marker":
            parts.append(f'<span class="marker ins" title="수정 #{cid_esc} 추가 위치">[추가 #{cid_esc}]</span>')
        elif kind == "removed":
            parts.append(f'<del class="removed" title="수정 #{cid_esc}">{text}</del>')
        elif kind == "added":
            parts.append(f'<ins class="added" title="수정 #{cid_esc}">{text}</ins>')
        else:
            parts.append(f'<span class="other" title="수정 #{cid_esc}">{text}</span>')
    return "".join(parts)


def export_html_proof(
    report: dict[str, Any],
    *,
    preset: str = "stm",
    model_name: str | None = None,
    author_reviewed: bool = False,
) -> str:
    """Build a self-contained offline HTML proofreading & provenance sheet."""
    _, data = _resolve_source_and_comparison(report)
    disclosure = build_disclosure(data, preset=preset, model_name=model_name, author_reviewed=author_reviewed)
    stats = _optional(data, "change_statistics", dict, {})
    rate_percent = finite_rate(stats["rate_percent"]) if "rate_percent" in stats else 0.0

    verification = data.get("verification") if isinstance(data.get("verification"), dict) else {}
    persona = data.get("persona") if isinstance(data.get("persona"), dict) else {}
    style = data.get("style") if isinstance(data.get("style"), dict) else {}
    changes = _optional(data, "changes", list, [])
    rejected = _optional(data, "rejected_edits", list, [])
    notes = _optional(data, "notes", list, [])

    rows = []
    for item in changes:
        if not isinstance(item, dict) or "id" not in item:
            raise InputError("리포트의 changes 항목 형식이 올바르지 않습니다.")
        repl_raw = item.get("replacement")
        repl_text = "(삭제)" if repl_raw is None or repl_raw == "" else _esc(repl_raw)
        rows.append(
            "<tr>"
            f"<td>{_esc(item['id'])}</td>"
            f"<td><code>{_esc(item.get('rule') or '')}</code></td>"
            f"<td class='orig'>{_esc(item.get('original') or '')}</td>"
            f"<td class='repl'>{repl_text}</td>"
            f"<td>{_esc(item.get('reason') or '')}</td>"
            "</tr>"
        )
    changes_table = (
        "<table><thead><tr><th>#</th><th>범주</th><th>원문</th><th>수정본</th><th>수정 이유</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        if rows else "<p class='muted'>적용된 수정이 없습니다.</p>"
    )

    notes_section = ""
    if notes:
        items_html = []
        for n in notes:
            if not isinstance(n, dict) or not {"category", "quote", "note"} <= set(n):
                raise InputError("리포트의 notes 항목 형식이 올바르지 않습니다.")
            items_html.append(
                f"<li><strong>[{_esc(n['category'])}]</strong> "
                f"<blockquote>{_esc(n['quote'])}</blockquote>"
                f"<p>{_esc(n['note'])}</p></li>"
            )
        notes_section = f"<section><h2>필자 확인 메모 ({len(notes)}건 · 원문 미수정)</h2><ul class='notes'>{''.join(items_html)}</ul></section>"

    rejected_section = ""
    if rejected:
        ritems = []
        for r in rejected:
            if not isinstance(r, dict):
                raise InputError("리포트의 rejected_edits 항목 형식이 올바르지 않습니다.")
            edit = r.get("edit") if isinstance(r.get("edit"), dict) else {}
            ritems.append(
                f"<li><code>{_esc(r.get('reason') or 'unknown')}</code> — "
                f"<del>{_esc(edit.get('original') or '')}</del> → "
                f"{_esc(edit.get('replacement') or '(삭제)')}</li>"
            )
        rejected_section = f"<section><h2>보존 검사로 제외된 제안 ({len(rejected)}건)</h2><ul class='rejected'>{''.join(ritems)}</ul></section>"

    passed_label = (
        "통과" if verification.get("passed") is True
        else ("차단" if verification.get("passed") is False else "미확인")
    )
    return (
        "<!doctype html>\n"
        "<html lang='ko'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>ClearWrite 교정지 · Proofreading Sheet</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:0;padding:28px;color:#18202e;background:#f6f7fa;line-height:1.75}"
        ".sheet{max-width:1160px;margin:auto;background:#fff;border:1px solid #dfe3ea;border-radius:12px;padding:28px 32px}"
        "h1{margin:0 0 8px;font-size:24px}h2{margin:28px 0 12px;font-size:17px;border-bottom:1px solid #dfe3ea;padding-bottom:6px}"
        ".meta{display:flex;flex-wrap:wrap;gap:10px 18px;font-size:13px;color:#556070;margin-bottom:18px}"
        ".grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}"
        ".box{border:1px solid #dfe3ea;border-radius:8px;padding:16px 18px;white-space:pre-wrap;font-family:Georgia,'Nanum Myeongjo',serif;font-size:15px;line-height:1.9}"
        "del.removed{background:#fbe3df;text-decoration:line-through;text-decoration-color:#a3392e}"
        "ins.added{background:#dde8ff;text-decoration:none;border-bottom:2px solid #2a46b8}"
        ".marker{font-family:system-ui,sans-serif;font-size:11px;padding:1px 4px;border-radius:4px;border:1px dashed #2a46b8;color:#2a46b8}"
        ".marker.del{border-color:#a3392e;color:#a3392e}"
        "table{width:100%;border-collapse:collapse;font-size:13px}th,td{border:1px solid #dfe3ea;padding:8px 10px;text-align:left;vertical-align:top}"
        "th{background:#f1f4f9}td.orig{color:#8a4a42}td.repl{color:#1c3291}"
        ".disclosure{background:#f4f6fb;border-left:3px solid #2a46b8;padding:14px 16px;border-radius:0 8px 8px 0;font-size:13px}"
        ".notes blockquote{margin:4px 0;padding-left:10px;border-left:2px solid #c27a1a;color:#4a5568}"
        ".muted{color:#667085;font-size:13px}code{background:#eef1f6;padding:1px 5px;border-radius:4px;font-size:12px}"
        "@media print{body{background:#fff;padding:0}.sheet{border:0;padding:0}}"
        "@media(max-width:800px){.grid{grid-template-columns:1fr}}"
        "</style></head><body><div class='sheet'>"
        f"<h1>ClearWrite 교정지 <span>v{_esc(__version__)}</span></h1>"
        "<div class='meta'>"
        f"<span><strong>편집자:</strong> {_esc(persona.get('label') or persona.get('id') or '기본')}</span>"
        f"<span><strong>말끝(문장 끝 말투):</strong> {_esc(style.get('label') or '원문 유지')}</span>"
        f"<span><strong>적용 수정:</strong> {len(changes)}곳</span>"
        f"<span><strong>실제 변경률:</strong> {rate_percent:.2f}%</span>"
        f"<span><strong>보존 검사:</strong> {passed_label}</span>"
        f"<span><strong>원문 해시:</strong> <code>{_esc(str(verification.get('original_sha256') or '')[:12])}</code></span>"
        f"<span><strong>수정본 해시:</strong> <code>{_esc(str(verification.get('candidate_sha256') or '')[:12])}</code></span>"
        "</div>"
        "<div class='grid'>"
        f"<div><h2>원문</h2><div class='box'>{_render_segments_html(data['before_segments'])}</div></div>"
        f"<div><h2>수정본</h2><div class='box'>{_render_segments_html(data['after_segments'])}</div></div>"
        "</div>"
        f"<section><h2>수정 내역 및 이유 ({len(changes)}건)</h2>{changes_table}</section>"
        f"{notes_section}"
        f"{rejected_section}"
        "<section><h2>AI 활용 공개문 초안 ("
        f"{_esc(disclosure['preset']['label'])})</h2>"
        "<div class='disclosure'>"
        f"<p><strong>EN:</strong> {_esc(disclosure['statement_en'])}</p>"
        f"<p><strong>KO:</strong> {_esc(disclosure['statement_ko'])}</p>"
        f"<p class='muted'>{_esc(disclosure['guidance']['ko'])} {_esc(disclosure['disclaimer_ko'])}</p>"
        "</div></section>"
        "<p class='muted'>보존 검사 통과는 의미·사실 보존의 증명이 아닙니다(semantic_equivalence: not_established). "
        "최종 문장은 필자가 원문과 대조해 확인하세요.</p>"
        "</div></body></html>\n"
    )


def _append_runs(parent: ET.Element, text: str, *, tag: str = "t", bold: bool = False, italic: bool = False) -> None:
    """Append OOXML runs splitting newlines into <w:br/>."""
    def run() -> ET.Element:
        el = ET.SubElement(parent, _w("r"))
        if bold or italic:
            props = ET.SubElement(el, _w("rPr"))
            for name, on in (("b", bold), ("i", italic)):
                if on:
                    ET.SubElement(props, _w(name))
        return el

    # A kept carriage return shows up in Word as a trailing space.
    for idx, segment in enumerate(lf(_xml_safe(text)).split("\n")):
        if idx > 0:
            ET.SubElement(run(), _w("br"))
        if segment:
            el = ET.SubElement(run(), _w(tag))
            el.set(f"{{{XML_NS}}}space", "preserve")
            el.text = segment


def _style(kind: str, style_id: str, name: str, body: str, *, based: str | None = "Normal") -> str:
    return (f'<w:style w:type="{kind}" w:styleId="{style_id}"><w:name w:val="{name}"/>'
            + (f'<w:basedOn w:val="{based}"/>' if based else "") + body + '</w:style>')


def _heading_style(level: int, size: int) -> str:
    return _style("paragraph", f"Heading{level}", f"heading {level}",
                  f'<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="120" w:after="60"/>'
                  f'<w:outlineLvl w:val="{level - 1}"/></w:pPr><w:rPr><w:b/><w:bCs/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr>')


# Without this part Word falls back to each reader's own template, so Hangul could land in any font.
# autoSpace is off: Word would draw 84명 like 84 명, which reads as a spacing edit.
STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{W_NS}"><w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Malgun Gothic" w:hAnsi="Malgun Gothic" w:eastAsia="Malgun Gothic" w:cs="Times New Roman"/>'
    '<w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-US" w:eastAsia="ko-KR" w:bidi="ar-SA"/>'
    '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:autoSpaceDE w:val="0"/><w:autoSpaceDN w:val="0"/>'
    '<w:spacing w:after="160" w:line="259" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
    '</w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
    '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/>'
    '<w:tblCellMar><w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/>'
    '<w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
    + _heading_style(1, 32) + _heading_style(2, 28) + _heading_style(3, 24)
    + _style("paragraph", "ListParagraph", "List Paragraph", '<w:qFormat/><w:pPr><w:spacing w:after="60"/></w:pPr>')
    + _style("paragraph", "FootnoteText", "footnote text",
             '<w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr><w:rPr><w:sz w:val="18"/><w:szCs w:val="18"/></w:rPr>')
    + _style("character", "FootnoteReference", "footnote reference", '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>', based=None)
    + _style("table", "TableGrid", "Table Grid",
             '<w:tblPr><w:tblBorders>' + "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
                                                 for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
             + '</w:tblBorders></w:tblPr><w:tblStylePr w:type="firstRow"><w:rPr><w:b/><w:bCs/></w:rPr>'
             '<w:tcPr><w:shd w:val="clear" w:color="auto" w:fill="F1F4F9"/></w:tcPr></w:tblStylePr>', based="TableNormal")
    + '</w:styles>'
)
LIST_STEP = 440  # indent of one list level, in twentieths of a point
PAGE_WIDTH = 9026  # shared among table columns; Word scales it to the real page


def _paragraph_props(p: ET.Element, *props: tuple[str, dict[str, str]]) -> ET.Element:
    ppr = ET.SubElement(p, _w("pPr"))
    for tag, attributes in props:
        ET.SubElement(ppr, _w(tag), {_w(k): v for k, v in attributes.items()})
    return ppr


def _numbering_xml(lists: list[tuple[int | None, str]]) -> ET.Element:
    """One definition per list, so that every list shows exactly the numbers written in the text."""
    root = ET.Element(_w("numbering"))
    for n, (start, style) in enumerate(lists, 1):
        abstract = ET.SubElement(root, _w("abstractNum"), {_w("abstractNumId"): str(n)})
        ET.SubElement(abstract, _w("multiLevelType"), {_w("val"): "hybridMultilevel"})
        for level in range(9):
            lvl = ET.SubElement(abstract, _w("lvl"), {_w("ilvl"): str(level)})
            for tag, value in (("start", str(1 if start is None else start)), ("numFmt", "bullet" if start is None else "decimal"),
                               ("lvlText", "•◦▪"[level % 3] if start is None else f"%{level + 1}{style}"), ("lvlJc", "left")):
                ET.SubElement(lvl, _w(tag), {_w("val"): value})
            _paragraph_props(lvl, ("ind", {"left": str(LIST_STEP * (level + 1)), "hanging": str(LIST_STEP)}))
    for n in range(1, len(lists) + 1):
        num = ET.SubElement(root, _w("num"), {_w("numId"): str(n)})
        ET.SubElement(num, _w("abstractNumId"), {_w("val"): str(n)})
    return root


class _WordBody:
    """Writes laid-out rows as paragraphs, lists, tables and footnotes with tracked changes."""

    def __init__(self, edits: list[dict[str, Any]], author: str) -> None:
        self.edits, self.author = edits, author
        self.initials = _initials(author)
        self.timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.document = ET.Element(_w("document"))
        self.body = ET.SubElement(self.document, _w("body"))
        self.comments = ET.Element(_w("comments"))
        self.footnotes = ET.Element(_w("footnotes"))
        self.lists: dict[Any, int] = {}
        self.notes: dict[str, int] = {}
        self.anchors: dict[int, list[tuple[ET.Element, ET.Element | None]]] = {}
        self.next_id = 1

    def alloc_id(self) -> int:
        """One counter for comments and revisions, so that they never collide in OOXML."""
        self.next_id += 1
        return self.next_id - 1

    def add_comment(self, text: str) -> int:
        cid = self.alloc_id()
        comment = ET.SubElement(self.comments, _w("comment"), {
            _w("id"): str(cid), _w("author"): self.author, _w("date"): self.timestamp, _w("initials"): self.initials})
        _append_runs(ET.SubElement(comment, _w("p")), text)
        return cid

    def comment_reference(self, cid: int) -> ET.Element:
        run = ET.Element(_w("r"))
        ET.SubElement(run, _w("commentReference"), {_w("id"): str(cid)})
        return run

    def paragraph(self, parent: ET.Element | None = None) -> ET.Element:
        return ET.SubElement(self.body if parent is None else parent, _w("p"))

    def pieces(self, p: ET.Element, pieces: list[Piece], look: Span | None = None) -> None:
        bold, italic = (look.bold, look.italic) if look else (False, False)
        for piece in pieces:
            first = len(p)
            if piece.kind == "same":
                _append_runs(p, piece.text, bold=bold, italic=italic)
            else:
                change = ET.SubElement(p, _w(piece.kind), {
                    _w("id"): str(self.alloc_id()), _w("author"): self.author, _w("date"): self.timestamp})
                _append_runs(change, piece.text, tag="delText" if piece.kind == "del" else "t", bold=bold, italic=italic)
            for edit in piece.edits:
                self.anchors.setdefault(edit, []).extend((p, child) for child in p[first:])

    def spans(self, p: ET.Element, cells: list[tuple[Span, list[Piece]]]) -> None:
        for span, pieces in cells:
            if span.ref is not None:
                run = ET.SubElement(p, _w("r"))
                props = ET.SubElement(run, _w("rPr"))
                ET.SubElement(props, _w("rStyle"), {_w("val"): "FootnoteReference"})
                for name, on in (("b", span.bold), ("i", span.italic)):
                    if on:
                        ET.SubElement(props, _w(name))
                ET.SubElement(run, _w("footnoteReference"), {_w("id"): str(self.note_id(span.ref))})
            self.pieces(p, pieces, span)

    def note_id(self, label: str) -> int:
        return self.notes.setdefault(label, len(self.notes) + 1)

    def write(self, rows: list[Row]) -> None:
        table: ET.Element | None = None
        aligns: list[str | None] = []
        after_note = False
        for index, row in enumerate(rows):
            line = row.line
            kind = line.kind if line else "plain"
            empty = row.single and not row.parts
            if after_note and empty:
                continue  # blank lines around footnote text would only leave empty paragraphs behind
            after_note = kind == "note"
            if kind in {"row", "rule"}:
                if table is None:
                    group = list(takewhile(lambda r: r.line is not None and r.line.group == line.group,
                                           islice(rows, index, None)))
                    aligns = group[1].line.key
                    table = self.table(group)
                if kind == "row":
                    self.table_row(table, row, aligns, header=row is group[0])
                p = table
            else:
                table = None
                p = self.footnote(row) if kind == "note" else self.text(row, kind)
            for _, _, edits in row.parts:
                for edit in edits or ():
                    if edit not in self.anchors and p is not table:
                        self.anchors[edit] = [(p, None)]
        if len(self.body) and self.body[-1].tag == _w("tbl"):
            self.paragraph()  # Word needs a paragraph after a table that ends the document

    def text(self, row: Row, kind: str) -> ET.Element:
        p = self.paragraph()
        line = row.line
        if kind == "heading":
            _paragraph_props(p, ("pStyle", {"val": f"Heading{line.level}"}))
        elif kind == "item":
            # Bullets have no count to keep, so all of them share one definition.
            key = line.key if line.key[1] is not None else (0, None, "")
            number = self.lists.setdefault(key, len(self.lists) + 1)
            ppr = _paragraph_props(p, ("pStyle", {"val": "ListParagraph"}), ("numPr", {}))
            for tag, value in (("ilvl", line.level), ("numId", number)):
                ET.SubElement(ppr[-1], _w(tag), {_w("val"): str(value)})
        elif kind == "more":
            _paragraph_props(p, ("pStyle", {"val": "ListParagraph"}), ("ind", {"left": str(LIST_STEP * (line.level + 1))}))
        if row.fields is not None:
            for cells in row.fields:
                self.spans(p, cells)
        else:
            for old, new, edits in row.parts:
                if edits is None:
                    self.pieces(p, [Piece("same", old)])
                else:
                    self.pieces(p, [Piece(k, t, edits) for k, t in (("del", old), ("ins", new)) if t])
        return p

    def footnote(self, row: Row) -> ET.Element:
        note = ET.SubElement(self.footnotes, _w("footnote"), {_w("id"): str(self.note_id(row.line.key))})
        p = self.paragraph(note)
        _paragraph_props(p, ("pStyle", {"val": "FootnoteText"}))
        run = ET.SubElement(p, _w("r"))
        ET.SubElement(ET.SubElement(run, _w("rPr")), _w("rStyle"), {_w("val"): "FootnoteReference"})
        ET.SubElement(run, _w("footnoteRef"))
        _append_runs(p, " ")
        self.spans(p, row.fields[0])
        return p

    def table(self, group: list[Row]) -> ET.Element:
        if len(self.body) and self.body[-1].tag == _w("tbl"):
            self.paragraph()  # tables that touch become one table in Word
        table = ET.SubElement(self.body, _w("tbl"))
        props = ET.SubElement(table, _w("tblPr"))
        for tag, attributes in (("tblStyle", {"val": "TableGrid"}), ("tblW", {"w": "5000", "type": "pct"}),
                                ("tblLook", {"val": "0020", "firstRow": "1", "lastRow": "0", "firstColumn": "0",
                                             "lastColumn": "0", "noHBand": "1", "noVBand": "1"})):
            ET.SubElement(props, _w(tag), {_w(k): v for k, v in attributes.items()})
        texts = [[max(sum(2 if ord(c) > 0x1100 else 1 for _, ps in cells for piece in ps if piece.kind == kind or piece.kind == "same"
                          for c in piece.text) for kind in ("del", "ins")) for cells in row.fields] for row in group if row.fields]
        weights = [min(40, max(6, *(row[c] + 2 for row in texts))) for c in range(len(texts[0]))]
        self.widths = [PAGE_WIDTH * weight // sum(weights) for weight in weights]
        grid = ET.SubElement(table, _w("tblGrid"))
        for width in self.widths:
            ET.SubElement(grid, _w("gridCol"), {_w("w"): str(width)})
        return table

    def table_row(self, table: ET.Element, row: Row, aligns: list[str | None], *, header: bool) -> None:
        tr = ET.SubElement(table, _w("tr"))
        props = ET.SubElement(tr, _w("trPr"))
        ET.SubElement(props, _w("cantSplit"))
        if header:
            ET.SubElement(props, _w("tblHeader"))
        for cells, align, width in zip(row.fields, aligns, self.widths):
            tc = ET.SubElement(tr, _w("tc"))
            ET.SubElement(ET.SubElement(tc, _w("tcPr")), _w("tcW"), {_w("w"): str(width), _w("type"): "dxa"})
            p = self.paragraph(tc)
            _paragraph_props(p, ("spacing", {"before": "40", "after": "40", "line": "240", "lineRule": "auto"}),
                             *([("jc", {"val": align})] if align else []))
            self.spans(p, cells)

    def attach_comments(self) -> None:
        """One comment per edit, around everything the edit changed in the body.

        Word silently drops comments inside footnotes, so those sit on the footnote number in the body.
        """
        marks = {run[-1].get(_w("id")): (p, run) for p in self.body.iter(_w("p")) for run in p
                 if len(run) and run[-1].tag == _w("footnoteReference")}
        in_notes = {id(p): marks[note.get(_w("id"))] for note in self.footnotes for p in note}
        starts: dict[int, list[ET.Element]] = {}  # new elements before and after an existing one
        ends: dict[int, list[ET.Element]] = {}
        touched: dict[int, ET.Element] = {}
        for number, edit in enumerate(self.edits):
            cid = self.add_comment(f"[{edit.get('rule') or 'edit'}] {edit.get('reason') or ''}")
            places = self.anchors.get(number) or [(self.body.find(f".//{_w('p')}"), None)]
            places = [x for x in places if id(x[0]) not in in_notes] or [in_notes[id(x[0])] for x in places]
            (first, start), (last, end) = places[0], places[-1]
            opening = ET.Element(_w("commentRangeStart"), {_w("id"): str(cid)})
            closing = [ET.Element(_w("commentRangeEnd"), {_w("id"): str(cid)}), self.comment_reference(cid)]
            if start is None:  # nothing visible changed there: an empty range at the end of the paragraph
                closing.insert(0, opening)
            else:
                starts.setdefault(id(start), []).append(opening)
            ends.setdefault(id(last if end is None else end), []).extend(closing)
            touched.update({id(first): first, id(last): last})
        for p in touched.values():
            children = []
            for child in p:
                children += [*starts.get(id(child), ()), child, *ends.get(id(child), ())]
            p[:] = children + ends.get(id(p), [])


OFFICE_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WORD_TYPES = "application/vnd.openxmlformats-officedocument.wordprocessingml"


def _package(parts: dict[str, bytes]) -> bytes:
    """Zip the Word parts and declare each of them. `document` is the main part."""
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    relationships = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    content_types = (
        head + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(f'<Override PartName="/word/{name}.xml" ContentType="{WORD_TYPES}.{name}{".main" if name == "document" else ""}+xml"/>'
                  for name in parts) + '</Types>')
    root_rels = (head + relationships + f'<Relationship Id="rId1" Type="{OFFICE_RELS}/officeDocument" Target="word/document.xml"/>'
                 '</Relationships>')
    doc_rels = (head + relationships + "".join(
        f'<Relationship Id="rId{n}" Type="{OFFICE_RELS}/{name}" Target="{name}.xml"/>'
        for n, name in enumerate((x for x in parts if x != "document"), 1)) + '</Relationships>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        archive.writestr("_rels/.rels", root_rels.encode("utf-8"))
        archive.writestr("word/_rels/document.xml.rels", doc_rels.encode("utf-8"))
        for name, data in parts.items():
            archive.writestr(f"word/{name}.xml", data)
    return buffer.getvalue()


def export_docx(report: dict[str, Any], *, author: str = "ClearWrite", genre: str | None = None) -> tuple[bytes, list[str]]:
    """Build a .docx with native Word tracked changes, comments and formatting.

    With genre 'fiction', `- ` lines are dialogue and stay as they are.
    Also returns what the user should know: which marks were left as plain text, and why.
    """
    if genre is not None and (not isinstance(genre, str) or genre not in GENRES):
        raise InputError("글 종류는 " + ", ".join(GENRES) + " 가운데 하나여야 합니다.")
    source_text, data = _resolve_source_and_comparison(report)
    raw_edits = _optional(data, "applied_edits", list, [])
    for e in raw_edits:
        if (not isinstance(e, dict) or not {"start", "end", "original", "replacement"} <= set(e)
                or type(e["start"]) is not int or type(e["end"]) is not int
                or not 0 <= e["start"] <= e["end"] <= len(source_text)
                or not isinstance(e["original"], str) or not isinstance(e["replacement"], str)):
            raise InputError("DOCX 생성할 편집 항목 형식이 올바르지 않습니다.")
    edits = sorted(raw_edits, key=lambda e: (e["start"], e["end"]))
    cursor = 0
    for edit in edits:
        if edit["start"] < cursor or source_text[edit["start"]:edit["end"]] != edit["original"]:
            raise InputError("DOCX 생성 중 편집 위치가 원문과 일치하지 않습니다.")
        cursor = edit["end"]
    notes = _optional(data, "notes", list, [])

    rows, notices = layout(source_text, edits, dash_lists=genre != "fiction")
    word = _WordBody(edits, (_xml_safe(author).strip() or "ClearWrite")[:80])
    word.write(rows)
    word.attach_comments()

    if notes:
        word.paragraph()
        _append_runs(word.paragraph(), "[ClearWrite 필자 확인 메모 — 원문 미수정]")
        for item in notes:
            if not isinstance(item, dict) or not {"category", "quote", "note"} <= set(item):
                raise InputError("리포트의 notes 항목 형식이 올바르지 않습니다.")
            p = word.paragraph()
            cid = word.add_comment(f"[{item['category']}] {item['note']}")
            ET.SubElement(p, _w("commentRangeStart"), {_w("id"): str(cid)})
            _append_runs(p, f"• {item['quote']} — {item['note']}")
            ET.SubElement(p, _w("commentRangeEnd"), {_w("id"): str(cid)})
            p.append(word.comment_reference(cid))

    def xml(root: ET.Element) -> bytes:
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    parts = {"document": xml(word.document), "styles": STYLES_XML.encode("utf-8"), "comments": xml(word.comments)}
    if word.lists:
        parts["numbering"] = xml(_numbering_xml([(start, style) for _, start, style in word.lists]))
    if word.notes:
        for n, tag in ((0, "continuationSeparator"), (-1, "separator")):
            rule = ET.Element(_w("footnote"), {_w("type"): tag, _w("id"): str(n)})
            ET.SubElement(ET.SubElement(word.paragraph(rule), _w("r")), _w(tag))
            word.footnotes.insert(0, rule)
        parts["footnotes"] = xml(word.footnotes)
    return _package(parts), notices


def export_docx_tracked(report: dict[str, Any], *, author: str = "ClearWrite") -> bytes:
    """The .docx of export_docx without the notices."""
    return export_docx(report, author=author)[0]
