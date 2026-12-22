"""Loopback editor: consent-gated rewriting, model style assessments and diffs."""
from __future__ import annotations
import errno
import html
import json
import os
from functools import partial
from pathlib import Path
import re
import secrets
import socket
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any
from urllib.parse import quote
from . import __version__
from .comparison import comparison
from .core import InputError, MODES, analyze, apply_plan, checked_text, make_plan, resolve_proposals, text_hash, visible_length
from .disclosure import PRESETS as DISCLOSURE_PRESETS, build_disclosure
from .export import export_docx, export_html_proof
from .io import strict_json
from .jobs import BusyError, Jobs
from .model_cli import backend_status, connection_check, model_plan, model_style
from .personas import DEFAULT_PERSONA, INTENSITIES, PERSONAS, edit_budget, gate_options, get_persona, resolve_style
from .styles import KEEP, STYLES, conformance
from .providers import ProviderError
from . import revive as rv

WEB = Path(__file__).with_name('web')

def persona_options() -> str:
    return ''.join(
        f'<option value="{p.id}" data-summary="{html.escape(p.summary)}" data-style="{p.default_style}"{" selected" if p.id == DEFAULT_PERSONA else ""}>'
        f'{html.escape(p.label)} · {INTENSITIES[p.intensity]}{" · 말투 변경" if p.changes_voice else ""}</option>'
        for p in PERSONAS.values())

def style_options() -> str:
    # The empty value lets the persona choose (formal 합니다체, friendly 해요체, others keep).
    return '<option value="" selected>편집자 기본값</option>' + ''.join(
        f'<option value="{s.id}">{html.escape(s.label)}{" · " + html.escape(s.example) if s.example else ""}</option>'
        for s in STYLES.values())

def disclosure_options() -> str:
    return ''.join(
        f'<option value="{p["id"]}">{html.escape(p["label"])}</option>'
        for p in DISCLOSURE_PRESETS.values())

STRENGTH_LABELS = {'weak': '약하게', 'strong': '강하게', 'blocked': '살리기 안 함'}
GENRE_ORDER = ('notice', 'blog', 'essay', 'fiction', 'technical', 'academic')

def revive_genre_options() -> str:
    # Blocked genres stay in the list so the screen can say why and point to polish instead.
    out = []
    for gid in GENRE_ORDER:
        g = rv.GENRES[gid]
        default = ' · 덧붙임 기본 선택' if g.default_selected else ''
        out.append(f'<option value="{g.id}" data-blocked="{html.escape(g.blocked_reason)}" data-strength="{g.auto}"'
                   f'{" selected" if g.id == "blog" else ""}>{html.escape(g.label)} · {"기본 " if g.auto != "blocked" else ""}{STRENGTH_LABELS[g.auto]}{default}</option>')
    return ''.join(out)

def revive_strength_options() -> str:
    # 'auto' follows the genre (blog weak, essay and fiction strong). 'off' is left out: it only blocks.
    return ('<option value="auto" selected>글 종류 기본값</option>'
            '<option value="weak">약하게 · 문단 순서 유지, 덧붙임 적게</option>'
            '<option value="strong">강하게 · 문장 재구성, 덧붙임 허용</option>')

def revive_source_options() -> str:
    return (f'<option value="ai" selected>AI가 쓴 초안 · {html.escape(rv.VOICE["title"])} 목소리</option>'
            '<option value="human">내가 쓴 글 · 필자 문체 증폭</option>')

PAGE = (
    (WEB / 'index.html').read_text(encoding='utf-8')
    .replace('__STYLE__', (WEB / 'app.css').read_text(encoding='utf-8'))
    .replace('__SCRIPT__', (WEB / 'app.js').read_text(encoding='utf-8'))
    .replace('__VERSION__', __version__)
    .replace('__PERSONA_OPTIONS__', persona_options())
    .replace('__STYLE_OPTIONS__', style_options())
    .replace('__DISCLOSURE_OPTIONS__', disclosure_options())
    .replace('__GENRE_OPTIONS__', revive_genre_options())
    .replace('__SOURCE_OPTIONS__', revive_source_options())
    .replace('__STRENGTH_OPTIONS__', revive_strength_options())
    .replace('__VOICE_TITLE__', html.escape(rv.VOICE['title']))
)
DEMO_TEXT = ('처음 도구를 사용하는 분들은 다음 절차를 참고하여 설정을 진행할 수 있습니다. '
             '설정을 시작하기 전에는 원본 파일을 별도로 보관해야 합니다.\n\n'
             '설정이 끝나면 결과 파일을 열어 내용이 올바른지 확인하세요. '
             '문제가 있다면 원본 파일로 돌아가 다시 확인하면 됩니다.')

def _parse_terms(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > 100:
        raise InputError('바꾸지 말 단어는 최대 100개 목록이어야 합니다.')
    terms: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise InputError('바꾸지 말 단어는 각 1~500자의 비어 있지 않은 문자열이어야 합니다.')
        cleaned = item.strip()
        if not cleaned or len(cleaned) > 500:
            raise InputError('바꾸지 말 단어는 각 1~500자의 비어 있지 않은 문자열이어야 합니다.')
        terms.append(checked_text(cleaned))
    return tuple(dict.fromkeys(terms))

def _parse_voice(value: Any) -> str:
    if value is None or value == '':
        return ''
    if not isinstance(value, str) or len(value) > 3000:
        raise InputError('내 말투 예시는 3,000자 이하 문자열이어야 합니다.')
    return checked_text(value, allow_empty=True)

def _optional_str(value: Any, label_name: str, default: str | None = None) -> str | None:
    if value is None:
        return default
    if not isinstance(value, str):
        raise InputError(f'{label_name}은(는) 문자열이어야 합니다.')
    cleaned = value.strip()
    return cleaned if cleaned else default

def demo() -> dict:
    old = '처음 도구를 사용하는 분들은 다음 절차를 참고하여 설정을 진행할 수 있습니다.'
    proposal = {'schema_version': '1.0', 'source_sha256': text_hash(DEMO_TEXT), 'edits': [
        {'original': old, 'replacement': '처음 도구를 사용하는 분들은 다음 절차를 따라 차근차근 설정할 수 있습니다.',
         'reason': '처음 사용하는 독자라는 맥락과 가능성 표현을 유지하며 동작을 직접적으로 썼습니다.', 'rule': 'demo-context'},
        {'original': '설정이 끝나면 결과 파일을 열어 내용이 올바른지 확인하세요.',
         'replacement': '설정이 끝나면 결과 파일을 열고, 내용이 올바른지 확인하세요.',
         'reason': '파일을 여는 동작과 내용을 확인하는 동작의 연결을 다듬었습니다.', 'rule': 'demo-context'}]}
    result = apply_plan(DEMO_TEXT, resolve_proposals(DEMO_TEXT, proposal))
    result.update(comparison(DEMO_TEXT, result))
    result.update(backend='demo', model=None, mode='personal', terms=[], demonstration=True, source_text=DEMO_TEXT, model_requests=0)
    return result

REVIVE_EXAMPLE = WEB / 'revive_example.json'

def revive_demo() -> dict:
    """A saved revive run (blog, recorded 2026-12-19 with Claude sonnet). Loading it sends nothing."""
    report = with_selection(json.loads(REVIVE_EXAMPLE.read_text(encoding='utf-8')))
    return {**report, 'demonstration': True, 'recorded_model_requests': report.get('model_requests'),
            'model_requests': 0}

def with_selection(report: dict) -> dict:
    """Start from the genre's default selection. A report missing an ending or claim starts unselected
    until the user confirms it on screen."""
    if report.get('status') == 'unconfirmable':
        return {**report, 'selection': None}
    return {**report, **revive_view(report, report.get('default_selected_additions') or [])}

def revive_view(report: dict, keep: Any, acknowledge_missing: bool = False) -> dict:
    """Selection plus the length and rhythm of the chosen text, for the screen."""
    selection = rv.select_additions(report, keep, acknowledge_missing=acknowledge_missing)
    source = max(1, visible_length(report['source_text']))
    return {'selection': {**selection, 'length_ratio': round(visible_length(selection['text']) / source, 3),
                          'metrics': rv.signals(selection['text'])}}

def rewrite_job(data: dict, cancel: threading.Event) -> dict:
    text = checked_text(data['text'])
    backend, mode = data.get('backend'), data.get('mode', 'personal')
    if backend not in {'codex', 'claude'} or not isinstance(mode, str) or mode not in MODES:
        raise InputError('모델과 편집 기준을 확인하세요.')
    if mode != 'preserve' and data.get('allow_model') is not True:
        raise InputError('선택한 모델 서비스로 원문을 전송하는 데 동의해야 합니다.')
    model = _optional_str(data.get('model'), '모델 이름', None)
    terms = _parse_terms(data.get('terms'))
    voice = _parse_voice(data.get('voice'))
    persona = get_persona(data.get('persona'))
    style = resolve_style(persona, data.get('style') or None)
    max_change, policy = edit_budget(persona, style)
    plan = make_plan(text, mode='preserve', terms=terms) if mode == 'preserve' else model_plan(
        text, backend=backend, allow_model=True, model=model, mode=mode, terms=terms, voice=voice, cancel=cancel,
        persona=persona.id, style=style.id)
    gates = gate_options(persona)
    result = apply_plan(text, plan, terms=terms, max_change=max_change, policy=policy,
                        guard_hedging=(mode == 'academic'), **gates)
    result.update(comparison(text, result))
    result.update(backend='preserve' if mode == 'preserve' else backend, model=None if mode == 'preserve' else model,
                  mode=mode, terms=list(terms),
                  source_text=text, demonstration=False,
                  model_requests=0 if mode == 'preserve' else None, cli_runs=0 if mode == 'preserve' else 1,
                  persona=persona.public(), edit_budget={'max_change': max_change, 'policy': policy}, gates=gates,
                  style=style.public())
    if style.id != KEEP and mode != 'preserve':
        result['style_conformance'] = {'before': conformance(text, style.id, terms=terms),
                                       'after': conformance(result['text'], style.id, terms=terms)}
    return result

def reapply_selected(data: dict) -> dict:
    """Re-apply a user-chosen subset of edits locally without calling any model."""
    if not isinstance(data.get('text'), str):
        raise InputError('원문은 문자열이어야 합니다.')
    text = checked_text(data['text'])
    plan = data.get('plan')
    if not isinstance(plan, dict) or not isinstance(plan.get('edits'), list):
        raise InputError('재적용할 편집 계획이 올바르지 않습니다.')
    selected = data.get('selected')
    all_edits = plan['edits']
    if not isinstance(selected, list) or any(type(i) is not int or not 1 <= i <= len(all_edits) for i in selected):
        raise InputError('선택한 수정 번호가 유효하지 않습니다.')
    if len(set(selected)) != len(selected):
        raise InputError('선택한 수정 번호가 중복되었습니다.')
    # Mode is required: silently defaulting to personal would drop academic hedging guards.
    mode = data.get('mode')
    if not isinstance(mode, str) or mode not in MODES:
        raise InputError('편집 기준(mode)을 지정해야 합니다.')
    terms = _parse_terms(data.get('terms'))
    persona = get_persona(data.get('persona'))
    style = resolve_style(persona, data.get('style') or None)
    max_change, policy = edit_budget(persona, style)
    chosen = [all_edits[i - 1] for i in sorted(selected)]
    if any(not isinstance(item, dict) for item in chosen):
        raise InputError('편집 항목 형식이 올바르지 않습니다.')
    subset_plan = {**plan, 'edits': chosen}
    gates = gate_options(persona)
    result = apply_plan(text, subset_plan, terms=terms, max_change=max_change, policy=policy,
                        guard_hedging=(mode == 'academic'), **gates)
    result.update(comparison(text, result))
    # Provenance comes from the original result; an unknown origin is an error, not a guess.
    raw_backend = _optional_str(data.get('backend'), '백엔드 이름', None)
    if mode != 'preserve' and raw_backend is None:
        raise InputError('원래 결과의 백엔드를 지정해야 합니다.')
    backend = 'preserve' if mode == 'preserve' else raw_backend
    model = None if mode == 'preserve' else _optional_str(data.get('model'), '모델 이름', None)
    result.update(backend=backend, model=model, mode=mode, terms=list(terms), source_text=text,
                  demonstration=(backend == 'demo'), model_requests=0, cli_runs=0,
                  persona=persona.public(), edit_budget={'max_change': max_change, 'policy': policy},
                  gates=gates, style=style.public(), selected_indices=sorted(selected))
    if style.id != KEEP and mode != 'preserve':
        result['style_conformance'] = {'before': conformance(text, style.id, terms=terms),
                                       'after': conformance(result['text'], style.id, terms=terms)}
    return result

def style_job(data: dict, cancel: threading.Event) -> dict:
    candidate = data.get('candidate') or None
    result = model_style(data['text'], candidate=candidate, backend=data.get('backend'),
                         allow_model=data.get('allow_model') is True, model=data.get('model') or None,
                         cancel=cancel)
    return {**result, 'source_text': data['text'], 'candidate_text': candidate}

REVIVE_KEYS = {'action', 'text', 'source', 'genre', 'strength', 'backend', 'check_backend', 'model', 'check_model',
               'allow_model', 'terms', 'voice', 'core'}

def validate_revive_request(data: dict) -> None:
    """Checks that need no model; blocked genres and strength 'off' fail here, before any job starts."""
    if set(data) - REVIVE_KEYS or not isinstance(data.get('text'), str):
        raise InputError('요청 형식이 올바르지 않습니다.')
    checked_text(data['text'])
    if any(data.get(k) is not None and not isinstance(data[k], str)
           for k in ('source', 'genre', 'strength', 'backend', 'check_backend')):
        raise InputError('요청 형식이 올바르지 않습니다.')
    rv.resolve_settings(data.get('source'), data.get('genre'), data.get('strength') or 'auto')
    if data.get('backend') not in {'codex', 'claude'} or data.get('allow_model') is not True:
        raise InputError('모델을 선택하고 원문 전송에 동의하세요.')
    if data.get('check_backend') not in (None, 'codex', 'claude'):
        raise InputError('대조 모델은 codex 또는 claude여야 합니다.')
    _optional_str(data.get('model'), '모델 이름', None)
    _optional_str(data.get('check_model'), '대조 모델 이름', None)
    _parse_terms(data.get('terms'))
    _parse_voice(data.get('voice'))
    if data.get('core') is not None and not isinstance(data['core'], dict):
        raise InputError('핵심 목록은 JSON 객체여야 합니다.')

def revive_job(data: dict, cancel: threading.Event) -> dict:
    return with_selection(rv.revive(checked_text(data['text']), source=data['source'], genre=data['genre'],
                     strength=data.get('strength') or 'auto', backend=data['backend'],
                     check_backend=data.get('check_backend'), allow_model=True,
                     model=_optional_str(data.get('model'), '모델 이름', None),
                     check_model=_optional_str(data.get('check_model'), '대조 모델 이름', None),
                     terms=_parse_terms(data.get('terms')), voice=_parse_voice(data.get('voice')),
                     core=data.get('core'), cancel=cancel))

def revive_select(data: dict) -> dict:
    """Re-assemble a revive result with the chosen additions locally, without any model call."""
    if set(data) - {'report', 'keep', 'acknowledge_missing'} or not isinstance(data.get('report'), dict):
        raise InputError('덧붙임 선택 요청 형식이 올바르지 않습니다.')
    keep = data.get('keep')
    if not isinstance(keep, (str, list)):
        raise InputError('남길 덧붙임은 번호 목록이나 none, default, all이어야 합니다.')
    acknowledged = data.get('acknowledge_missing', False)
    if type(acknowledged) is not bool:
        raise InputError('확인 값이 올바르지 않습니다.')
    view = revive_view(data['report'], keep, acknowledged)['selection']
    return {**view, 'model_requests': 0}

class PortInUse(InputError):
    """A fixed port that another program already holds, or that this machine refuses (EACCES, e.g. an
    excluded or privileged range). Port 0 (automatic) never raises this."""

# Windows lets a second socket share a port when both ask for SO_REUSEADDR, so the editor
# could start "successfully" while another program answered its requests. Bind exclusively there.
EXCLUSIVE_BIND = os.name == 'nt' and hasattr(socket, 'SO_EXCLUSIVEADDRUSE')
PORT_BUSY_ERRNOS = {errno.EADDRINUSE, errno.EACCES}
PORT_BUSY_WINERRORS = {10048, 10013}  # WSAEADDRINUSE, WSAEACCES (held exclusively or reserved)

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not EXCLUSIVE_BIND
    def __init__(self, port: int = 0):
        if type(port) is not int or not 0 <= port <= 65535:
            raise InputError('유효하지 않은 포트입니다.')
        self.token, self.nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        self.processing = threading.BoundedSemaphore(2)
        self.jobs = Jobs(self.processing)
        self.instance_id = secrets.token_urlsafe(18)
        try:
            super().__init__(('127.0.0.1', port), Handler)
        except OSError as exc:
            if port and (exc.errno in PORT_BUSY_ERRNOS or getattr(exc, 'winerror', None) in PORT_BUSY_WINERRORS):
                raise PortInUse(f'{port}번 포트는 이미 다른 프로그램이 쓰고 있거나 이 컴퓨터에서 쓸 수 없습니다. '
                                '다른 포트를 고르거나 --port 0(자동)으로 실행하세요.') from exc
            raise
        self.origin = f'http://127.0.0.1:{self.server_port}'
    def server_bind(self) -> None:
        # This editor only serves loopback. HTTPServer's reverse-DNS lookup is
        # unnecessary and can delay startup on hosts with a slow resolver.
        if EXCLUSIVE_BIND:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
    def server_close(self) -> None:
        self.jobs.close()
        super().server_close()

class Handler(BaseHTTPRequestHandler):
    server_version = 'ClearWrite'
    sys_version = ''
    def log_message(self, format: str, *args: Any) -> None:
        pass
    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(10)
    def send(self, code: int, body: Any, *, page: bool = False) -> None:
        data = body.encode('utf-8') if page else json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8' if page else 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', f"default-src 'none'; script-src 'nonce-{self.server.nonce}'; style-src 'nonce-{self.server.nonce}'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
    def send_bytes(self, code: int, data: bytes, *, content_type: str, filename: str, notice: str = '') -> None:
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        if notice:
            self.send_header('X-ClearWrite-Notice', quote(notice))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
    def valid_host(self) -> bool:
        return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'
    def authorized(self, *, origin_required: bool = False) -> bool:
        origin = self.headers.get('Origin')
        return (self.valid_host() and (origin == self.server.origin if origin_required else origin in (None, self.server.origin))
                and secrets.compare_digest(self.headers.get('X-ClearWrite-Token', '').encode('utf-8'), self.server.token.encode('ascii')))
    def do_GET(self) -> None:
        if not self.valid_host():
            self.send(403, {'error': 'Host 거부'})
        elif self.path == '/':
            self.send(200, PAGE.replace('__TOKEN__', self.server.token).replace('__NONCE__', self.server.nonce), page=True)
        elif self.path == '/api/health':
            self.send(200, {'app': 'ClearWrite', 'version': __version__, 'instance_id': self.server.instance_id})
        elif not self.authorized():
            self.send(403, {'error': '동일 출처와 CSRF 토큰이 필요합니다.'})
        elif self.path == '/api/status':
            self.send(200, {**backend_status(), 'style_assessment': {'backends': ['codex', 'claude'],
                            'requires_model_consent': True, 'calibrated': False}})
        elif self.path == '/api/connection':
            # Runs each CLI's own version and sign-in status commands; no prose or model request.
            self.send(200, connection_check())
        elif self.path == '/api/revive/example':
            self.send(200, revive_demo())
        elif self.path == '/api/example':
            self.send(200, demo())
        elif re.fullmatch(r'/api/jobs/[A-Za-z0-9_-]{24}', self.path):
            result = self.server.jobs.get(self.path.rsplit('/', 1)[1])
            self.send(200 if result else 404, result or {'error': '작업이 없거나 만료되었습니다.'})
        else:
            self.send(404, {'error': '없는 경로'})
    def do_POST(self) -> None:
        if not self.authorized(origin_required=True):
            self.send(403, {'error': '동일 출처와 CSRF 토큰이 필요합니다.'})
            return
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            self.send(415, {'error': 'JSON만 허용됩니다.'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            max_body = 1_000_000 if self.path in {'/api/reapply', '/api/disclose', '/api/export', '/api/revive/select'} else 100_000
            if not 0 < length <= max_body or self.headers.get('Transfer-Encoding'):
                self.send(413, {'error': '요청이 너무 크거나 길이가 없습니다.'})
                return
            data = strict_json(self.rfile.read(length).decode('utf-8'))
            if not isinstance(data, dict):
                raise InputError('요청 형식이 올바르지 않습니다.')
            if self.path == '/api/shutdown':
                if data:
                    raise InputError('종료 요청 형식이 올바르지 않습니다.')
                self.server.jobs.close()
                self.send(200, {'status': 'stopping'})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if re.fullmatch(r'/api/jobs/[A-Za-z0-9_-]{24}/cancel', self.path):
                result = self.server.jobs.cancel(self.path.split('/')[3])
                self.send(200 if result else 404, result or {'error': '작업이 없습니다.'})
                return
            if self.path in {'/api/reapply', '/api/disclose', '/api/export', '/api/revive/select'}:
                if not self.server.processing.acquire(blocking=False):
                    raise BusyError('다른 작업이 진행 중입니다.')
                try:
                    if self.path == '/api/revive/select':
                        self.send(200, revive_select(data))
                    elif self.path == '/api/reapply':
                        allowed = {'text', 'plan', 'selected', 'mode', 'persona', 'style', 'terms', 'backend', 'model'}
                        if set(data) - allowed or not isinstance(data.get('text'), str):
                            raise InputError('요청 형식이 올바르지 않습니다.')
                        checked_text(data['text'])
                        self.send(200, reapply_selected(data))
                    elif self.path == '/api/disclose':
                        allowed = {'report', 'preset', 'model', 'author_reviewed'}
                        if set(data) - allowed or not isinstance(data.get('report'), dict):
                            raise InputError('공개문 요청 형식이 올바르지 않습니다.')
                        preset = _optional_str(data.get('preset'), '공개문 형식', 'stm') or 'stm'
                        model_name = _optional_str(data.get('model'), '모델 이름', None)
                        reviewed = data.get('author_reviewed', False)
                        if type(reviewed) is not bool:
                            raise InputError('검토 확인 값이 올바르지 않습니다.')
                        self.send(200, build_disclosure(data['report'], preset=preset, model_name=model_name, author_reviewed=reviewed))
                    else:
                        allowed = {'report', 'format', 'preset', 'model', 'author', 'author_reviewed', 'genre'}
                        if set(data) - allowed or not isinstance(data.get('report'), dict):
                            raise InputError('내보내기 요청 형식이 올바르지 않습니다.')
                        fmt = data.get('format')
                        if fmt == 'html':
                            preset = _optional_str(data.get('preset'), '공개문 형식', 'stm') or 'stm'
                            model_name = _optional_str(data.get('model'), '모델 이름', None)
                            reviewed = data.get('author_reviewed', False)
                            if type(reviewed) is not bool:
                                raise InputError('검토 확인 값이 올바르지 않습니다.')
                            html_doc = export_html_proof(data['report'], preset=preset, model_name=model_name, author_reviewed=reviewed)
                            self.send_bytes(200, html_doc.encode('utf-8'), content_type='text/html; charset=utf-8', filename='clearwrite-proof.html')
                        elif fmt == 'docx':
                            author = _optional_str(data.get('author'), '작성자 이름', 'ClearWrite') or 'ClearWrite'
                            docx_bytes, notices = export_docx(data['report'], author=author, genre=data.get('genre'))
                            self.send_bytes(200, docx_bytes,
                                            content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                                            filename='clearwrite-tracked.docx', notice=' '.join(notices))
                        else:
                            raise InputError('내보내기 형식은 html 또는 docx여야 합니다.')
                finally:
                    self.server.processing.release()
                return
            if self.path == '/api/jobs':
                action = data.get('action')
                if action == 'rewrite':
                    # 'candidate' stays accepted (and ignored) for clients built against the older shared key set.
                    allowed = {'action', 'text', 'candidate', 'mode', 'persona', 'style', 'backend', 'model', 'allow_model', 'terms', 'voice'}
                    if set(data) - allowed or not isinstance(data.get('text'), str):
                        raise InputError('요청 형식이 올바르지 않습니다.')
                    checked_text(data['text'])
                    if data.get('backend') not in {'codex', 'claude'} or (data.get('mode') != 'preserve' and data.get('allow_model') is not True):
                        raise InputError('모델을 선택하고 원문 전송에 동의하세요.')
                    _optional_str(data.get('model'), '모델 이름', None)
                    _parse_terms(data.get('terms'))
                    _parse_voice(data.get('voice'))
                    resolve_style(get_persona(data.get('persona')), data.get('style') or None)
                    task = partial(rewrite_job, data)
                elif action == 'style':
                    # 'mode', 'persona' and 'style' stay accepted (and ignored) for older clients.
                    allowed = {'action', 'text', 'candidate', 'mode', 'persona', 'style', 'backend', 'model', 'allow_model'}
                    if set(data) - allowed or not isinstance(data.get('text'), str):
                        raise InputError('요청 형식이 올바르지 않습니다.')
                    checked_text(data['text'])
                    if data.get('backend') not in {'codex', 'claude'} or data.get('allow_model') is not True:
                        raise InputError('모델을 선택하고 분석할 글의 전송에 동의하세요.')
                    _optional_str(data.get('model'), '모델 이름', None)
                    if data.get('candidate') is not None and not isinstance(data['candidate'], str):
                        raise InputError('수정본은 문자열이어야 합니다.')
                    if data.get('candidate'):
                        checked_text(data['candidate'])
                    task = partial(style_job, data)
                elif action == 'revive':
                    validate_revive_request(data)
                    task = partial(revive_job, data)
                else:
                    raise InputError('허용하지 않는 작업입니다.')
                self.send(202, self.server.jobs.start(task))
                return
            if self.path != '/api/process':
                self.send(404, {'error': '없는 경로'})
                return
            allowed = {'action', 'text', 'mode', 'backend', 'model', 'terms'}
            if set(data) - allowed or not isinstance(data.get('text'), str):
                raise InputError('요청 형식이 올바르지 않습니다.')
            terms = _parse_terms(data.get('terms'))
            if not self.server.processing.acquire(blocking=False):
                raise BusyError('다른 작업이 진행 중입니다.')
            try:
                if data.get('action') == 'analyze':
                    result = analyze(data['text'], terms=terms)
                elif data.get('action') == 'rewrite':
                    if data.get('backend', 'builtin') != 'builtin' and data.get('mode') != 'preserve':
                        raise InputError('지원하지 않는 엔진입니다.')
                    mode = data.get('mode', 'personal')
                    result = apply_plan(data['text'], make_plan(data['text'], mode=mode, terms=terms),
                                        terms=terms, guard_hedging=(mode == 'academic'))
                    result.update(comparison(data['text'], result))
                else:
                    raise InputError('허용하지 않는 작업입니다.')
                self.send(200, result)
            finally:
                self.server.processing.release()
        except BusyError as exc:
            self.send(429, {'error': str(exc)})
        except (InputError, ProviderError, UnicodeError, ValueError) as exc:
            self.send(400, {'error': str(exc)})
        except (TimeoutError, OSError):
            self.send(408, {'error': '요청 시간이 초과되었습니다.'})

def serve(port: int = 0, open_browser: bool = False) -> None:
    if type(port) is not int or not (port == 0 or 1024 <= port <= 65535):
        raise InputError('포트는 0(자동) 또는 1024~65535 범위여야 합니다.')
    with Server(port) as server:
        print(f'ClearWrite: {server.origin}\n이 컴퓨터에서만 접근됩니다. 종료: Ctrl+C 또는 화면의 앱 종료', flush=True)
        if open_browser:
            webbrowser.open(server.origin)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
