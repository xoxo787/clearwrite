"""ClearWrite CLI. No API key, account, model or installation needed for builtin mode."""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .core import (InputError, MODES, DEFAULT_MIN_RETENTION, analyze, apply_plan, make_plan, prepare,
                   proposal_schema, resolve_proposals, verify)
from .disclosure import PRESETS as DISCLOSURE_PRESETS, build_disclosure
from .export import export_docx, export_html_proof
from .io import dumps, ensure_destination, read_json, read_text, write_bytes, write_text, write_text_then
from .personas import BUILTIN_PERSONAS, PERSONAS, edit_budget, gate_options, get_persona, resolve_style
from .styles import KEEP, STYLES, conformance
from .providers import ProviderError, ollama_plan
from .revive import GENRES as REVIVE_GENRES, SOURCES as REVIVE_SOURCES, STRENGTHS as REVIVE_STRENGTHS, VOICE as REVIVE_VOICE


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="clearwrite", description="맑은글: 한국어·영어 최소 윤문 및 문체 분석")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("analyze", "rewrite", "prepare", "plan", "apply", "verify", "detect"):
        c = sub.add_parser(name)
        c.add_argument("input", help="UTF-8 텍스트/Markdown 파일. - 는 표준입력")
        c.add_argument("-o", "--output", help="텍스트 또는 JSON 출력 파일 (명령에 따라 다름)")
        c.add_argument("--force", action="store_true", help="기존 출력만 교체. 입력 파일은 교체 불가")
        c.add_argument("--term", action="append", default=[], help="보호할 고유명사/용어, 여러 번 지정 가능")
        if name in {"rewrite", "plan", "prepare", "apply", "verify"}:
            c.add_argument("--mode", choices=sorted(MODES), default="personal")
        if name in {"rewrite", "prepare"}:
            c.add_argument("--voice", help="문체 참고 UTF-8 파일, 최대 3,000자")
        if name in {"rewrite", "apply", "verify"}:
            c.add_argument("--min-retention", type=float, default=None,
                           help=f"정보 압축 방지용 최소 분량 비율(기본 {DEFAULT_MIN_RETENTION}, natural은 0.75, 0이면 해제). 짧은 글은 완화 적용")
        if name in {"rewrite", "prepare", "apply", "verify"}:
            c.add_argument("--persona", choices=list(PERSONAS), default=None,
                           help="편집자: 말투와 고치는 정도. 기본 editor(담백한 편집자)")
            c.add_argument("--style", choices=list(STYLES), default=None,
                           help="말끝(문장 끝 말투). 비우면 편집자 기본값: formal 합니다체, friendly 해요체, 나머지 keep")
        if name in {"rewrite", "apply"}:
            c.add_argument("--report", help="전후 점수·수정 내역·보존 검사를 담는 JSON. 원문도 포함됨")
            c.add_argument("--max-change", type=float, default=None, help="비우면 편집자 기본값(editor 0.35)")
            c.add_argument("--policy", choices=["atomic", "safe-subset"], default=None,
                           help="비우면 편집자 기본값(editor atomic)")
        if name == "rewrite":
            c.add_argument("--backend", choices=["builtin", "codex", "claude", "ollama"], default="builtin")
            c.add_argument("--allow-model", action="store_true", help="선택한 Codex/Claude 모델 서비스로 원문 전송 동의")
            c.add_argument("--model", help="모델 이름. Codex/Claude에서 비우면 CLI 기본값")
            c.add_argument("--ollama-port", type=int, default=11434)
            c.add_argument("--timeout", type=float, default=120)
        if name == "prepare":
            c.add_argument("--proposals", action="store_true", help="문자 오프셋 대신 유일한 원문 구간으로 제안")
        if name == "apply":
            group = c.add_mutually_exclusive_group(required=True)
            group.add_argument("--plan", help="오프셋 포함 계획 JSON")
            group.add_argument("--proposals", help="오프셋 없는 제안 JSON")
            c.add_argument("--select", help="적용할 제안 번호(1부터). 예: 1,3,4. 비우면 전부")
            c.add_argument("--summary", action="store_true",
                           help="제안별 적용·제외 사유와 (-o 사용 시) 결과 본문을 표준오류에 한 번에 출력")
        if name == "verify":
            c.add_argument("candidate")
            c.add_argument("--max-change", type=float, default=None, help="비우면 편집자 기본값(editor 0.35)")
        if name == "detect":
            c.add_argument("--provider", choices=["style", "codex", "claude"], default="style")
            c.add_argument("--allow-model", action="store_true", help="선택한 모델로 문체 분석할 글 전송 동의")
            c.add_argument("--candidate", help="함께 분석할 수정본 UTF-8 파일")
            c.add_argument("--model", help="비우면 선택한 CLI 기본 모델")
            c.add_argument("--timeout", type=float, default=90)
    c = sub.add_parser("disclose", help="검수 JSON에서 저널·학회·KCI 형식 AI 활용 공개문 초안 생성")
    c.add_argument("report", help="ClearWrite 검수 리포트 JSON 파일")
    c.add_argument("--preset", choices=list(DISCLOSURE_PRESETS), default="stm", help="저널·분류 표준 형식")
    c.add_argument("--model", help="공개문에 적을 모델 이름(선택)")
    c.add_argument("--reviewed", action="store_true", help="저자가 모든 수정을 직접 검토·승인했음을 명시")
    c.add_argument("-o", "--output", help="공개문 JSON 출력 파일")
    c.add_argument("--force", action="store_true", help="기존 출력만 교체")

    c = sub.add_parser("export", help="검수 JSON을 독립 교정지 HTML 또는 Word(.docx) 변경 내용 추적으로 내보내기")
    c.add_argument("report", help="ClearWrite 검수 리포트 JSON 파일")
    c.add_argument("--format", choices=["html", "docx"], required=True, help="내보낼 형식")
    c.add_argument("--preset", choices=list(DISCLOSURE_PRESETS), default="stm", help="HTML 교정지 공개문 형식(HTML 형식 전용)")
    c.add_argument("--model", help="HTML 교정지 공개문에 적을 모델 이름(HTML 형식 전용)")
    c.add_argument("--reviewed", action="store_true", help="HTML 교정지 공개문에 저자 검토 완료 표시(HTML 형식 전용)")
    c.add_argument("--author", default="ClearWrite", help="DOCX 변경 내용 추적 작성자 표시(DOCX 형식 전용)")
    c.add_argument("--genre", choices=list(REVIVE_GENRES),
                   help="글 종류(DOCX 형식 전용). fiction이면 '- '로 시작하는 대화를 목록으로 바꾸지 않음")
    c.add_argument("-o", "--output", required=True, help="출력 파일 경로")
    c.add_argument("--force", action="store_true", help="기존 출력만 교체")

    c = sub.add_parser("revive", help="살리기: 글을 다시 쓰고 원문에 없는 덧붙임을 표시. 덧붙임은 revive-select로 골라 확정")
    c.add_argument("input", help="UTF-8 텍스트/Markdown 파일. - 는 표준입력")
    c.add_argument("--source", choices=list(REVIVE_SOURCES), required=True,
                   help=f"원문 종류(필수, 자동 판별 안 함): ai는 {REVIVE_VOICE['title']} 목소리, human은 필자 문체 증폭")
    c.add_argument("--genre", choices=list(REVIVE_GENRES), required=True,
                   help="글 종류. notice·technical·academic은 살리기를 하지 않고 다듬기를 안내")
    c.add_argument("--strength", choices=list(REVIVE_STRENGTHS), default="auto",
                   help="auto는 글 종류별 기본값(블로그 weak, 에세이·소설 strong). 수치는 미검증 초기값")
    c.add_argument("--backend", choices=["codex", "claude"], required=True, help="설치된 CLI 로그인을 쓰는 모델")
    c.add_argument("--check-backend", choices=["codex", "claude"], default=None,
                   help="핵심 대조 모델. 비우면 --backend와 같음(같은 계열 자기 검사 경고)")
    c.add_argument("--allow-model", action="store_true", help="선택한 모델 서비스로 원문 전송 동의")
    c.add_argument("--model", help="다시 쓰기 모델 이름. 비우면 CLI 기본값")
    c.add_argument("--check-model", help="핵심 대조 모델 이름. 비우면 CLI 기본값")
    c.add_argument("--timeout", type=float, default=240, help="모델 호출 한 번의 제한 시간(초, 1~300)")
    c.add_argument("--voice", help="사람 글일 때 필자의 다른 글 샘플 UTF-8 파일, 최대 3,000자")
    c.add_argument("--term", action="append", default=[], help="보호할 고유명사/용어, 여러 번 지정 가능")
    c.add_argument("--stage", choices=["decompose", "all"], default="all",
                   help="decompose는 핵심 목록 JSON만 만들고 멈춤")
    c.add_argument("--core", help="사람이 확인·수정한 핵심 목록 JSON(revive-core-1.0). 주면 분해를 건너뜀")
    c.add_argument("-o", "--output", help="검토본(덧붙임을 ⟦+N⟧…⟦/+N⟧로 표시) 또는 decompose의 핵심 목록 JSON")
    c.add_argument("--report", help="살리기 검수 JSON(revive-1.0). 원문 포함. revive-select의 입력")
    c.add_argument("--force", action="store_true", help="기존 출력만 교체. 입력 파일은 교체 불가")

    c = sub.add_parser("revive-select", help="살리기 덧붙임을 골라 최종 글 만들기. 모델 호출 없음")
    c.add_argument("report", help="revive --report로 만든 검수 JSON")
    c.add_argument("--keep-additions", required=True,
                   help="남길 덧붙임 번호(예: 1,3), none(모두 빼기), default(글 종류 기본값), all(고를 수 있는 것 전부)")
    c.add_argument("--acknowledge-missing", action="store_true", help="결말·주장이 빠진 결과임을 확인하고 확정")
    c.add_argument("-o", "--output", help="최종 글 출력 파일")
    c.add_argument("--final-report", help="선택 내역을 더한 검수 JSON 출력 파일")
    c.add_argument("--force", action="store_true", help="기존 출력만 교체")

    def host_common(c: argparse.ArgumentParser) -> None:
        c.add_argument("input", help="UTF-8 텍스트/Markdown 파일. - 는 표준입력")
        c.add_argument("--source", choices=list(REVIVE_SOURCES), required=True,
                       help=f"원문 종류(필수, 자동 판별 안 함): ai는 {REVIVE_VOICE['title']} 목소리, human은 필자 문체 증폭")
        c.add_argument("--genre", choices=list(REVIVE_GENRES), required=True,
                       help="글 종류. notice·technical·academic은 살리기를 하지 않고 다듬기를 안내")
        c.add_argument("--strength", choices=list(REVIVE_STRENGTHS), default="auto",
                       help="auto는 글 종류별 기본값(블로그 weak, 에세이·소설 strong)")
        c.add_argument("--voice", help="사람 글일 때 필자의 다른 글 샘플 UTF-8 파일, 최대 3,000자")
        c.add_argument("--term", action="append", default=[], help="보호할 고유명사/용어, 여러 번 지정 가능")
        c.add_argument("--core", help="현재 모델이 쓴 핵심 목록 JSON")
        c.add_argument("--draft", help="현재 모델이 쓴 다시 쓰기 JSON(조각 목록)")
        c.add_argument("--force", action="store_true", help="기존 출력만 교체")

    c = sub.add_parser("revive-prepare",
                       help="스킬용 살리기: 현재 모델이 할 다음 단계 작업 JSON을 출력. 모델 호출 없음")
    host_common(c)
    c.add_argument("-o", "--output", help="작업 JSON 출력 파일. 비우면 표준출력")

    c = sub.add_parser("revive-check",
                       help="스킬용 살리기: 현재 모델이 쓴 단계 결과를 검사해 검수 JSON(revive-1.0)을 만듦. 모델 호출 없음")
    host_common(c)
    c.add_argument("--check", help="현재 모델이 쓴 핵심 대조 JSON. 없으면 사건·주장은 확인 필요로 남음")
    c.add_argument("-o", "--output", help="검토본(덧붙임을 ⟦+N⟧…⟦/+N⟧로 표시) 출력 파일")
    c.add_argument("--report", help="살리기 검수 JSON(revive-1.0) 출력 파일. revive-select의 입력")

    c = sub.add_parser("serve", help="127.0.0.1에서 글 붙여넣기 화면 실행")
    c.add_argument("--port", type=int, default=0, help="0은 사용 가능한 포트 자동 선택")
    c.add_argument("--open", action="store_true", dest="open_browser")
    sub.add_parser("doctor", help="환경 및 가용 기능 확인. 비밀값이나 원문은 출력하지 않음")
    return p


def emit(value: Any, output: str | None, force: bool, inputs: tuple[str, ...]) -> None:
    text = value if isinstance(value, str) else dumps(value)
    if output:
        write_text(output, text, force=force, inputs=inputs)
    else:
        sys.stdout.write(text)
        if text and not text.endswith("\n"):
            sys.stdout.write("\n")


def select_edits(plan: Any, select: str | None) -> tuple[Any, list[int]]:
    """Keep only the chosen 1-based proposal numbers; return the numbers kept, in order."""
    edits = plan.get("edits") if isinstance(plan, dict) else None
    if not isinstance(edits, list):
        return plan, []
    if not select:
        return plan, list(range(1, len(edits) + 1))
    try:
        numbers = [int(x) for x in select.replace(" ", "").split(",") if x]
    except ValueError:
        raise InputError("--select에는 1,3처럼 쉼표로 구분한 번호를 쓰세요.") from None
    if not numbers or len(set(numbers)) != len(numbers) or any(n < 1 or n > len(edits) for n in numbers):
        raise InputError(f"--select 번호는 1~{len(edits)} 사이에서 겹치지 않게 고르세요.")
    numbers.sort()
    return {**plan, "edits": [edits[n - 1] for n in numbers]}, numbers


def summary_text(result: dict[str, Any], numbers: list[int], plan_edits: list[dict[str, Any]],
                 *, max_change: float, include_text: bool) -> str:
    """Compact per-proposal verdicts so a host model needs no extra file reads."""
    def pos_key(e: dict[str, Any]) -> tuple[Any, Any, str, str]:
        return e.get("start"), e.get("end"), e.get("original", ""), e.get("replacement", "")
    def text_key(e: dict[str, Any]) -> tuple[str, str]:
        return e.get("original", ""), e.get("replacement", "")
    applied_pos = {pos_key(e) for e in result["applied_edits"]}
    rejected_pos = {pos_key(r["edit"]): r["reason"] for r in result["rejected_edits"]}
    applied_txt = {text_key(e) for e in result["applied_edits"]}
    rejected_txt = {text_key(r["edit"]): r["reason"] for r in result["rejected_edits"]}
    check = result["verification"]
    lines = [f'상태: {result["status"]} · 적용 {len(result["applied_edits"])}곳 · 제외 {len(result["rejected_edits"])}곳 · '
             f'변경률 {check["character_change_rate"]:.1%} (한도 {max_change:.0%})']
    for n, e in zip(numbers, plan_edits):
        has_offsets = e.get("start") is not None and e.get("end") is not None
        pk = pos_key(e)
        tk = text_key(e)
        if (has_offsets and pk in applied_pos) or (not has_offsets and tk in applied_txt):
            verdict = "적용"
        elif has_offsets and pk in rejected_pos:
            verdict = f"제외({rejected_pos[pk]})"
        elif not has_offsets and tk in rejected_txt:
            verdict = f"제외({rejected_txt[tk]})"
        else:
            verdict = "보류(문서 검사 실패)"
        lines.append(f'[{n}] {verdict}  "{e.get("original", "")}" → "{e.get("replacement", "")}"  · {e.get("reason", "")}')
    for note in result.get("notes") or []:
        if isinstance(note, dict):
            lines.append(f'[메모:{note.get("category", "note")}] "{note.get("quote", "")}" · {note.get("note", "")}')
    if check["failures"]:
        lines.append("문서 검사 실패: " + ", ".join(check["failures"]))
    lines.append("AI 작성 확률이 아닙니다. 검사 통과는 의미 보존의 증명이 아닙니다.")
    if include_text:
        lines += ["--- 결과 본문 ---", result["text"]]
    return "\n".join(lines)


def doctor() -> dict[str, Any]:
    return {"version": __version__, "python": platform.python_version(), "platform": platform.system(),
            "builtin_ready": sys.version_info >= (3, 10), "runtime_dependencies": [],
            "codex_on_path": bool(shutil.which("codex")), "ollama_on_path": bool(shutil.which("ollama")),
            "claude_on_path": bool(shutil.which("claude")),
            "live_inference_tested_by_doctor": False, "network_requests": 0}


def write_report_then_output(report_path: str | None, report_text: str, value: Any, output: str | None,
                             force: bool, inputs: tuple[str, ...]) -> None:
    """Write the review report and the text output together: if the output fails, the report
    written just before is undone, so the two never disagree."""
    if not report_path:
        emit(value, output, force, inputs)
        return
    write_text_then(report_path, report_text, lambda: emit(value, output, force, inputs), force=force, inputs=inputs)


def _paths_collide(outputs: list[str]) -> bool:
    """Two output paths that name the same file. normcase folds case on Windows, where a new
    'Result.json' and 'result.json' are one file."""
    return len({os.path.normcase(str(Path(x).expanduser().resolve())) for x in outputs}) != len(outputs)


def run_revive_host(args: argparse.Namespace) -> int:
    """Skill path: build the next task or check the session model's stages. Never calls a model."""
    from . import revive as rv
    inputs = (args.input,) + tuple(x for x in (args.voice, args.core, args.draft, getattr(args, "check", None)) if x)
    outputs = [x for x in (args.output, getattr(args, "report", None)) if x]
    if _paths_collide(outputs):
        raise InputError("결과 파일과 검수 파일에는 서로 다른 경로를 사용하세요.")
    for path in outputs:
        ensure_destination(path, force=args.force, inputs=inputs)
    terms = tuple(args.term)
    if len(terms) > 100 or any(not t or len(t) > 500 for t in terms):
        raise InputError("바꾸지 말 단어는 각 1~500자, 최대 100개여야 합니다.")
    try:
        rv.resolve_settings(args.source, args.genre, args.strength)
    except rv.ReviveBlocked as exc:
        print(f"clearwrite: {exc}", file=sys.stderr)
        return 2
    text = read_text(args.input)
    voice = read_text(args.voice, max_chars=3000) if args.voice else ""
    core = read_json(args.core) if args.core else None
    draft = read_json(args.draft) if args.draft else None
    common = dict(source=args.source, genre=args.genre, strength=args.strength, terms=terms, voice=voice)
    if args.command == "revive-prepare":
        task = rv.host_task(text, core=core, draft=draft, **common)
        emit(task, args.output, args.force, inputs)
        print(f'살리기 {task["stage"]} 단계 작업입니다. {task["next"]} 모델 호출 0회.', file=sys.stderr)
        return 0
    if core is None or draft is None:
        raise InputError("revive-check에는 --core와 --draft가 필요합니다.")
    check = read_json(args.check) if args.check else None
    report = rv.host_report(text, core=core, draft=draft, check=check, **common)
    write_report_then_output(args.report, dumps(report), report["review_text"], args.output, args.force, inputs)
    print("\n".join(rv.summary_lines(report)), file=sys.stderr)
    return 2 if report["status"] == "unconfirmable" else 0


def run_revive(args: argparse.Namespace) -> int:
    from . import revive as rv
    if args.command == "revive-select":
        inputs = (args.report,)
        outputs = [x for x in (args.output, args.final_report) if x]
        if _paths_collide(outputs):
            raise InputError("최종 글과 검수 파일에는 서로 다른 경로를 사용하세요.")
        for path in outputs:
            ensure_destination(path, force=args.force, inputs=inputs)
        report = read_json(args.report)
        selection = rv.select_additions(report, args.keep_additions, acknowledge_missing=args.acknowledge_missing)
        write_report_then_output(args.final_report, dumps(rv.finalized_report(report, selection)),
                                 selection["text"], args.output, args.force, inputs)
        for notice in selection["notices"]:
            print(f"경고: {notice}", file=sys.stderr)
        print(f'덧붙임 {len(selection["selected_additions"])}곳을 남겼습니다. 의미 보존 증명이 아닙니다.', file=sys.stderr)
        return 0
    inputs = (args.input,) + tuple(x for x in (args.voice, args.core) if x)
    outputs = [x for x in (args.output, args.report) if x]
    if _paths_collide(outputs):
        raise InputError("결과 파일과 검수 파일에는 서로 다른 경로를 사용하세요.")
    for path in outputs:
        ensure_destination(path, force=args.force, inputs=inputs)
    terms = tuple(args.term)
    if len(terms) > 100 or any(not t or len(t) > 500 for t in terms):
        raise InputError("바꾸지 말 단어는 각 1~500자, 최대 100개여야 합니다.")
    try:
        # Blocked genres and strength 'off' stop before reading model options or calling a model.
        rv.resolve_settings(args.source, args.genre, args.strength)
    except rv.ReviveBlocked as exc:
        print(f"clearwrite: {exc}", file=sys.stderr)
        return 2
    text = read_text(args.input)
    voice = read_text(args.voice, max_chars=3000) if args.voice else ""
    common = dict(source=args.source, genre=args.genre, strength=args.strength, backend=args.backend,
                  allow_model=args.allow_model, model=args.model, terms=terms, timeout=args.timeout)
    if args.stage == "decompose":
        if args.core:
            raise InputError("--stage decompose와 --core는 함께 쓸 수 없습니다.")
        if args.report:
            raise InputError("--stage decompose는 검수 파일을 만들지 않습니다. --report 없이 -o로 핵심 목록을 저장하세요.")
        core = rv.decompose(text, **common)
        emit(core, args.output, args.force, inputs)
        print(f'핵심 {len(core["items"])}개를 뽑았습니다. 확인·수정한 뒤 --core로 넘기세요.', file=sys.stderr)
        return 0
    core = read_json(args.core) if args.core else None
    report = rv.revive(text, check_backend=args.check_backend, check_model=args.check_model, voice=voice,
                       core=core, **common)
    write_report_then_output(args.report, dumps(report), report["review_text"], args.output, args.force, inputs)
    print("\n".join(rv.summary_lines(report)), file=sys.stderr)
    return 2 if report["status"] == "unconfirmable" else 0


def main(argv: list[str] | None = None) -> int:
    # Windows pipes use a legacy encoding unless stdin is configured too.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="strict" if stream is sys.stdin else "backslashreplace")
            except (OSError, ValueError):
                pass
    args = parser().parse_args(argv)
    try:
        if args.command == "doctor":
            print(dumps(doctor()), end="")
            return 0
        if args.command == "serve":
            from .ui import serve
            serve(port=args.port, open_browser=args.open_browser)
            return 0
        if args.command == "disclose":
            inputs = (args.report,)
            if args.output:
                ensure_destination(args.output, force=args.force, inputs=inputs)
            report_data = read_json(args.report)
            value = build_disclosure(report_data, preset=args.preset, model_name=args.model,
                                     author_reviewed=args.reviewed)
            emit(value, args.output, args.force, inputs)
            return 0
        if args.command == "export":
            inputs = (args.report,)
            ensure_destination(args.output, force=args.force, inputs=inputs)
            report_data = read_json(args.report)
            if args.format == "html":
                write_text(args.output, export_html_proof(report_data, preset=args.preset,
                                                          model_name=args.model, author_reviewed=args.reviewed),
                           force=args.force, inputs=inputs)
            else:
                document, notices = export_docx(report_data, author=args.author, genre=args.genre)
                write_bytes(args.output, document, force=args.force, inputs=inputs)
                for notice in notices:
                    print(f"안내: {notice}", file=sys.stderr)
            return 0
        if args.command in {"revive", "revive-select"}:
            return run_revive(args)
        if args.command in {"revive-prepare", "revive-check"}:
            return run_revive_host(args)
        inputs = (args.input,)
        if args.command == "verify":
            inputs += (args.candidate,)
        if args.command == "apply":
            inputs += (args.plan or args.proposals,)
        if getattr(args, "voice", None):
            inputs += (args.voice,)
        if getattr(args, "candidate", None) and args.command == "detect":
            inputs += (args.candidate,)
        outputs = [x for x in (args.output, getattr(args, "report", None)) if x]
        if _paths_collide(outputs):
            raise InputError("결과 파일과 검수 파일에는 서로 다른 경로를 사용하세요.")
        for path in outputs:
            ensure_destination(path, force=args.force, inputs=inputs)
        text = read_text(args.input)
        terms = tuple(args.term)
        if len(terms) > 100 or any(not t or len(t) > 500 for t in terms):
            raise InputError("바꾸지 말 단어는 각 1~500자, 최대 100개여야 합니다.")
        if args.command in {"analyze", "detect"}:
            value = analyze(text, terms=terms)
            if args.command == "detect" and args.provider in {"codex", "claude"}:
                from .model_cli import model_style
                candidate = read_text(args.candidate) if args.candidate else None
                value = model_style(text, backend=args.provider, candidate=candidate,
                                    allow_model=args.allow_model, model=args.model, timeout=args.timeout)
        elif args.command == "plan":
            value = make_plan(text, mode=args.mode, terms=terms)
        elif args.command == "prepare":
            voice = read_text(args.voice, max_chars=3000) if args.voice else ""
            value = prepare(text, mode=args.mode, terms=terms, voice=voice, persona=args.persona, style=args.style)
            if args.proposals:
                value["instruction"] += "\nstart/end 없이 original/replacement/reason/rule만 작성한다. original은 원문에 정확히 한 번만 나오는 구간이어야 한다."
                value["output_schema"] = proposal_schema()
        elif args.command == "verify":
            selected = get_persona(args.persona)
            max_change, _ = edit_budget(selected, resolve_style(selected, args.style), args.max_change)
            value = verify(text, read_text(args.candidate), terms=terms, max_change=max_change,
                           min_retention=gate_options(selected, args.min_retention)["min_retention"],
                           guard_hedging=(args.mode == "academic"))
        else:
            persona = get_persona(args.persona)
            style = resolve_style(persona, args.style)
            max_change, policy = edit_budget(persona, style, args.max_change, args.policy)
            numbers: list[int] = []
            if args.command == "apply":
                plan, numbers = select_edits(read_json(args.plan or args.proposals), args.select)
                if args.proposals:
                    plan = resolve_proposals(text, plan)
                backend = "supplied-plan"
            else:
                backend = args.backend
                if args.mode == "preserve":
                    plan = make_plan(text, mode="preserve", terms=terms)
                elif args.backend in {"codex", "claude"}:
                    from .model_cli import model_plan
                    voice = read_text(args.voice, max_chars=3000) if args.voice else ""
                    plan = model_plan(text, backend=args.backend, allow_model=args.allow_model, model=args.model,
                                      mode=args.mode, terms=terms, voice=voice, timeout=args.timeout,
                                      persona=persona.id, style=style.id)
                elif args.backend == "ollama":
                    if not args.model:
                        raise InputError("--backend ollama에는 --model이 필요합니다. 모델을 자동 설치하지 않습니다.")
                    voice = read_text(args.voice, max_chars=3000) if args.voice else ""
                    plan = ollama_plan(text, model=args.model, mode=args.mode, terms=terms,
                                       voice=voice, port=args.ollama_port, timeout=args.timeout,
                                       persona=persona.id, style=style.id)
                else:
                    if args.voice:
                        raise InputError("builtin 모드는 내 말투 예시를 해석하지 않습니다. prepare 또는 Ollama를 사용하세요.")
                    if persona.id not in BUILTIN_PERSONAS or style.id != KEEP:
                        raise InputError("builtin 규칙은 편집자 말투나 말끝 선택을 적용하지 못합니다. "
                                         "proofreader·editor와 --style keep을 쓰거나 모델 백엔드를 선택하세요.")
                    plan = make_plan(text, mode=args.mode, terms=terms)
            gates = gate_options(persona, args.min_retention)
            result = apply_plan(text, plan, terms=terms, max_change=max_change, policy=policy,
                                guard_hedging=(args.mode == "academic"), **gates)
            result["source_text"] = text
            result["backend"] = backend
            result["mode"] = args.mode
            result["persona"] = persona.public()
            result["edit_budget"] = {"max_change": max_change, "policy": policy}
            result["gates"] = gates
            result["style"] = style.public()
            if style.id != KEEP:
                result["style_conformance"] = {"before": conformance(text, style.id, terms=terms),
                                               "after": conformance(result["text"], style.id, terms=terms)}
            from .comparison import comparison
            result.update(comparison(text, result))
            if args.report:
                write_text(args.report, dumps(result), force=args.force, inputs=inputs)
            emit(result["text"], args.output, args.force, inputs)
            if getattr(args, "summary", False):
                print(summary_text(result, numbers, plan["edits"], max_change=max_change,
                                   include_text=bool(args.output)), file=sys.stderr)
            else:
                print(f'{result["status"]}: 표현 점검 점수(참고) {result["before"]["ai_style_score"]} → {result["after"]["ai_style_score"]} / '
                      f'수정 {len(result["applied_edits"])}곳. AI 작성 확률이 아닙니다.', file=sys.stderr)
            if result["status"] == "blocked":
                return 2
            return 0
        emit(value, args.output, args.force, inputs)
        if args.command == "verify" and not value["passed"]:
            return 2
        return 0
    except (InputError, ProviderError, OSError, UnicodeError) as exc:
        print(f"clearwrite: {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\n중단했습니다.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
