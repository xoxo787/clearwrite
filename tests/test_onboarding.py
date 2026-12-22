"""First-run guidance: what a newcomer is told when a CLI is missing or signed out, and plain screen words."""
from __future__ import annotations
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from clearwrite import model_cli
from clearwrite.model_cli import SETUP, CLIInfo, connection_check, model_plan, model_style
from clearwrite.providers import ProviderError

TEXT = '회의는 오후 3시에 시작되어질 예정입니다.'
WEB = ROOT / 'src/clearwrite/web'


class GuidanceTests(unittest.TestCase):
    def rows(self, info, login=None):
        cli_info = lambda backend: info
        cli_info.cache_clear = lambda: None
        with patch.object(model_cli, 'cli_info', cli_info), \
                patch.object(model_cli, 'login_status', return_value=login), \
                patch.object(model_cli, 'model_options', return_value={'source': 'none', 'models': []}):
            return connection_check()['backends']

    def test_missing_cli_says_where_to_run_and_what_comes_next(self):
        rows = self.rows(None)
        self.assertEqual([row['id'] for row in rows], ['codex', 'claude'])
        for row in rows:
            with self.subTest(row['id']):
                self.assertIn('PowerShell(macOS·Linux는 터미널)', row['message'])
                self.assertIn('codex login' if row['id'] == 'codex' else 'claude auth login', row['message'])
                self.assertIn('앱 종료', row['message'])

    def test_signed_out_says_where_to_run_and_how_to_confirm(self):
        info = CLIInfo('codex', ('fixture',), '1.0')
        rows = self.rows(info, {'state': 'logged_out', 'method': 'none'})
        self.assertEqual([(row['id'], row['command']) for row in rows],
                         [('codex', 'codex login'), ('claude', 'claude auth login')])
        for row in rows:
            self.assertIn('PowerShell(macOS·Linux는 터미널)', row['message'])
            self.assertIn('[연결 점검]', row['message'])

    def test_request_without_cli_names_the_next_step(self):
        for backend, login in (('codex', 'codex login'), ('claude', 'claude auth login')):
            for call in (lambda: model_plan(TEXT, backend=backend, allow_model=True),
                         lambda: model_style(TEXT, backend=backend, allow_model=True)):
                with self.subTest(backend), patch.object(model_cli, 'cli_info', return_value=None):
                    with self.assertRaises(ProviderError) as caught:
                        call()
                    message = str(caught.exception)
                    self.assertIn(login, message)
                    self.assertIn('연결 점검', message)
                    self.assertIn(SETUP[backend]['docs'], message)

    def test_failed_request_points_to_the_login_command(self):
        for backend, login in (('codex', 'codex login'), ('claude', 'claude auth login')):
            info = CLIInfo(backend, (sys.executable, '-c', 'import sys; sys.stdin.read(); sys.exit(1)', '--'), '1.0')
            for call in (model_plan, model_style):
                with self.subTest(backend, call=call.__name__), patch.object(model_cli, 'cli_info', return_value=info):
                    with self.assertRaises(ProviderError) as caught:
                        call(TEXT, backend=backend, allow_model=True)
                    message = str(caught.exception)
                    self.assertIn(login, message)
                    # The exit code does not say which cause it was, so all are named before the command.
                    for cause in ('로그인', '사용량', '모델 이름'):
                        self.assertLess(message.index(cause), message.index(login))


class ScreenWordTests(unittest.TestCase):
    def test_old_names_are_gone_from_other_screens(self):
        for name, old in (('export.py', '페르소나:</strong>'), ('export.py', '문법 스타일'),
                          ('styles.py', "'원문 종결어미 유지'"), ('styles.py', '"원문 종결어미 유지"'),
                          ('styles.py', '알 수 없는 문법 스타일'), ('personas.py', '기본 문법 스타일'),
                          ('cli.py', '페르소나 기본값'), ('cli.py', '보호 용어는'), ('ui.py', '보호 용어는'),
                          ('web/app.js', '보호 용어 변경'), ('web/index.html', '개입 강도'),
                          ('core.py', '편집 후보 밀도')):
            with self.subTest(file=name, old=old):
                self.assertNotIn(old, (ROOT / 'src/clearwrite' / name).read_text(encoding='utf-8'))

    def test_revive_without_cli_gives_the_same_guidance(self):
        import threading
        from clearwrite import revive
        with patch.object(model_cli, 'cli_info', return_value=None), self.assertRaises(ProviderError) as caught:
            revive._call({}, {}, backend='claude', model=None, timeout=5, cancel=threading.Event(), runner=None)
        self.assertIn('claude auth login', str(caught.exception))
        self.assertIn(SETUP['claude']['docs'], str(caught.exception))

    def test_hard_words_are_replaced_on_screen(self):
        page = (WEB / 'index.html').read_text(encoding='utf-8') + (WEB / 'app.js').read_text(encoding='utf-8')
        for hard in ('로컬 규칙 분석', '로컬 규칙 후보 점수', '편집 후보', '개입 강도<', '>문법 스타일<'):
            with self.subTest(hard):
                self.assertNotIn(hard, page)
        for plain in ('표현 간단 점검', '말끝(문장 끝 말투)', 'AI 판정이 아닙니다'):
            with self.subTest(plain):
                self.assertIn(plain, page)

    def test_disabled_start_button_is_explained(self):
        script = (WEB / 'app.js').read_text(encoding='utf-8')
        self.assertRegex(script, r"loggedOut\(\) \? '로그인이 아직 안 돼 있습니다")
        self.assertRegex(script, r"ready\(\) \? '모델을 선택하고[^']*' :\s*'모델 연결이 아직 안 됐습니다")
        # Preserve mode sends nothing, so it must not ask for a model or consent.
        self.assertRegex(script, r"==='preserve' \? '원문 보존은 모델을 부르지 않습니다")

    def test_readme_source_run_covers_login_and_first_run(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        section = readme.split('### 소스에서 실행하기', 1)[1].split('\n## ', 1)[0]
        for needed in ('codex login', 'claude auth login', '예시 체험', '연결 점검'):
            with self.subTest(needed):
                self.assertIn(needed, section)


if __name__ == '__main__':
    unittest.main()
