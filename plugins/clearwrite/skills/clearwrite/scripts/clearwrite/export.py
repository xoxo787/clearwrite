"""Zero-dependency exports: standalone HTML proofreading sheet and Word DOCX tracked changes.

Uses only Python's standard library (html, io, xml.etree.ElementTree, zipfile).
All user prose and report metadata are strictly escaped; no external fonts, scripts, or network calls.
"""
from __future__ import annotations

from datetime import datetime, timezone
import html
import io
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from . import __version__
from .comparison import comparison
from .core import InputError
from .disclosure import build_disclosure, finite_rate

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
            parts.append("" if seg.get("text") is None else str(seg.get("text")))
        return "".join(parts), report
    source_text = report.get("source_text")
    if not isinstance(source_text, str):
        raise InputError("리포트에 원문(source_text 또는 before_segments)이 없어 내보낼 수 없습니다.")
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


def _lines(text: str) -> list[str]:
    """Split on CRLF, CR or LF; a kept carriage return shows up in Word as a trailing space."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _append_runs(parent: ET.Element, text: str, *, tag: str = "t") -> None:
    """Append OOXML runs splitting newlines into <w:br/>."""
    safe = _xml_safe(text)
    lines = _lines(safe)
    for idx, segment in enumerate(lines):
        if idx > 0:
            br_run = ET.SubElement(parent, _w("r"))
            ET.SubElement(br_run, _w("br"))
        if segment:
            run = ET.SubElement(parent, _w("r"))
            el = ET.SubElement(run, _w(tag))
            el.set(f"{{{XML_NS}}}space", "preserve")
            el.text = segment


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
    '</w:styles>'
)


def export_docx_tracked(report: dict[str, Any], *, author: str = "ClearWrite") -> bytes:
    """Generate a minimal OOXML .docx with native Word Tracked Changes (<w:del>/<w:ins>) and comments."""
    source_text, data = _resolve_source_and_comparison(report)
    raw_edits = _optional(data, "applied_edits", list, [])
    for e in raw_edits:
        if (not isinstance(e, dict) or not {"start", "end", "original", "replacement"} <= set(e)
                or type(e["start"]) is not int or type(e["end"]) is not int
                or not 0 <= e["start"] <= e["end"] <= len(source_text)
                or not isinstance(e["original"], str) or not isinstance(e["replacement"], str)):
            raise InputError("DOCX 생성할 편집 항목 형식이 올바르지 않습니다.")
    edits = sorted(raw_edits, key=lambda e: (e["start"], e["end"]))
    notes = _optional(data, "notes", list, [])
    author_name = _xml_safe(author.strip() or "ClearWrite")[:80]
    author_initials = _initials(author_name)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    doc = ET.Element(_w("document"))
    body = ET.SubElement(doc, _w("body"))
    comments_root = ET.Element(_w("comments"))

    # Single shared annotation ID counter so comments and revisions never collide in OOXML.
    next_id = 1

    def alloc_id() -> int:
        nonlocal next_id
        current = next_id
        next_id += 1
        return current

    def add_comment(text: str) -> int:
        cid = alloc_id()
        c_el = ET.SubElement(comments_root, _w("comment"), {
            _w("id"): str(cid),
            _w("author"): author_name,
            _w("date"): timestamp,
            _w("initials"): author_initials,
        })
        cp = ET.SubElement(c_el, _w("p"))
        _append_runs(cp, text)
        return cid

    paragraph = ET.SubElement(body, _w("p"))

    def emit_plain(chunk: str) -> None:
        nonlocal paragraph
        lines = _lines(chunk)
        for idx, line in enumerate(lines):
            if idx > 0:
                paragraph = ET.SubElement(body, _w("p"))
            if line:
                _append_runs(paragraph, line)

    def whole_breaks(text: str, end: int) -> str:
        """A piece that ends between \\r and \\n leaves the line break to the next piece."""
        return text[:-1] if text.endswith("\r") and source_text[end:end + 1] == "\n" else text

    cursor = 0
    for edit in edits:
        start, end = edit["start"], edit["end"]
        if type(start) is not int or type(end) is not int or start < cursor or source_text[start:end] != edit["original"]:
            raise InputError("DOCX 생성 중 편집 위치가 원문과 일치하지 않습니다.")
        replacement = edit["replacement"]
        if start > cursor:
            before = source_text[cursor:start]
            emit_plain(whole_breaks(before, start))
            if whole_breaks(before, start) != before and not replacement.startswith("\n"):
                # The accepted text keeps the \r before this edit as its own line break.
                replacement = "\n" + replacement
        rule_label = str(edit.get("rule") or "edit")
        reason_text = str(edit.get("reason") or "")
        cid = add_comment(f"[{rule_label}] {reason_text}")
        ET.SubElement(paragraph, _w("commentRangeStart"), {_w("id"): str(cid)})
        if edit["original"]:
            del_el = ET.SubElement(paragraph, _w("del"), {
                _w("id"): str(alloc_id()), _w("author"): author_name, _w("date"): timestamp,
            })
            _append_runs(del_el, whole_breaks(edit["original"], end), tag="delText")
        if replacement:
            ins_el = ET.SubElement(paragraph, _w("ins"), {
                _w("id"): str(alloc_id()), _w("author"): author_name, _w("date"): timestamp,
            })
            _append_runs(ins_el, whole_breaks(replacement, end), tag="t")
        ET.SubElement(paragraph, _w("commentRangeEnd"), {_w("id"): str(cid)})
        ref_run = ET.SubElement(paragraph, _w("r"))
        ET.SubElement(ref_run, _w("commentReference"), {_w("id"): str(cid)})
        cursor = end

    if cursor < len(source_text):
        emit_plain(source_text[cursor:])

    if notes:
        ET.SubElement(body, _w("p"))
        hdr = ET.SubElement(body, _w("p"))
        _append_runs(hdr, "[ClearWrite 필자 확인 메모 — 원문 미수정]")
        for item in notes:
            if not isinstance(item, dict) or not {"category", "quote", "note"} <= set(item):
                raise InputError("리포트의 notes 항목 형식이 올바르지 않습니다.")
            np = ET.SubElement(body, _w("p"))
            cid = add_comment(f"[{item['category']}] {item['note']}")
            ET.SubElement(np, _w("commentRangeStart"), {_w("id"): str(cid)})
            _append_runs(np, f"• {item['quote']} — {item['note']}")
            ET.SubElement(np, _w("commentRangeEnd"), {_w("id"): str(cid)})
            ref_run = ET.SubElement(np, _w("r"))
            ET.SubElement(ref_run, _w("commentReference"), {_w("id"): str(cid)})

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/comments.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '</Relationships>'
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" '
        'Target="comments.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        '</Relationships>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        archive.writestr("_rels/.rels", root_rels.encode("utf-8"))
        archive.writestr("word/_rels/document.xml.rels", doc_rels.encode("utf-8"))
        archive.writestr("word/document.xml", ET.tostring(doc, encoding="utf-8", xml_declaration=True))
        archive.writestr("word/styles.xml", STYLES_XML.encode("utf-8"))
        archive.writestr("word/comments.xml", ET.tostring(comments_root, encoding="utf-8", xml_declaration=True))
    return buffer.getvalue()
