"""Connection check: install, version and sign-in state from each CLI, without prose or model requests."""
from __future__ import annotations
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from clearwrite import model_cli
from clearwrite.model_cli import CLIInfo, SETUP, codex_models, connection_check, login_status, model_options
from clearwrite.ui import Server

CODEX = CLIInfo('codex', ('codex-fixture',), 'codex-cli 1.0')
CLAUDE = CLIInfo('claude', ('claude-fixture',), '2.0 (Claude Code)')


def completed(code=0, out=b'', err=b''):
    return subprocess.CompletedProcess([], code, out, err)


class LoginStatusTests(unittest.TestCase):
    def check(self, info, result):
        with patch('clearwrite.model_cli.subprocess.run', return_value=result) as run:
            value = login_status(info)
        return value, run.call_args

    def test_codex_chatgpt_sign_in_is_subscription(self):
        value, call = self.check(CODEX, completed(0, err=b'Logged in using ChatGPT\n'))
        self.assertEqual(value, {'state': 'logged_in', 'method': 'subscription'})
        self.assertEqual(call.args[0], ['codex-fixture', 'login', 'status'])

    def test_codex_api_key_sign_in_is_not_subscription(self):
        value, _ = self.check(CODEX, completed(0, out=b'Logged in using an API key - sk-proj-***\n'))
        self.assertEqual(value, {'state': 'logged_in', 'method': 'not_subscription'})

    def test_codex_warning_mentioning_chatgpt_does_not_hide_api_key(self):
        value, _ = self.check(CODEX, completed(0, out=b'Logged in using an API key - sk-***\n',
                                                err=b'Warning: ChatGPT sign-in unavailable\n'))
        self.assertEqual(value['method'], 'not_subscription')

    def test_codex_error_exit_is_unknown_not_logged_out(self):
        value, _ = self.check(CODEX, completed(2, err=b'Error: Not logged in to credential service\n'))
        self.assertEqual(value['state'], 'unknown')

    def test_codex_logged_out(self):
        value, _ = self.check(CODEX, completed(1, err=b'Not logged in\n'))
        self.assertEqual(value['state'], 'logged_out')

    def test_codex_unexpected_output_is_unknown(self):
        value, _ = self.check(CODEX, completed(2, err=b'error: unrecognized subcommand\n'))
        self.assertEqual(value['state'], 'unknown')

    def test_claude_subscription_keeps_no_account_details(self):
        status = {'loggedIn': True, 'authMethod': 'claude.ai', 'email': 'person@example.com',
                  'orgName': 'Example Org', 'subscriptionType': 'max'}
        value, call = self.check(CLAUDE, completed(0, out=json.dumps(status).encode()))
        self.assertEqual(value, {'state': 'logged_in', 'method': 'subscription'})
        self.assertNotIn('person@example.com', json.dumps(value))
        self.assertEqual(call.args[0], ['claude-fixture', 'auth', 'status', '--json'])

    def test_claude_ai_without_plan_is_not_labelled_subscription(self):
        value, _ = self.check(CLAUDE, completed(0, out=b'{"loggedIn": true, "authMethod": "claude.ai"}'))
        self.assertEqual(value, {'state': 'logged_in', 'method': 'unknown'})

    def test_claude_error_exit_is_unknown(self):
        value, _ = self.check(CLAUDE, completed(2, out=b'{"loggedIn": false, "authMethod": "none"}'))
        self.assertEqual(value['state'], 'unknown')

    def test_claude_console_sign_in_is_not_subscription(self):
        value, _ = self.check(CLAUDE, completed(0, out=b'{"loggedIn": true, "authMethod": "console"}'))
        self.assertEqual(value['method'], 'not_subscription')

    def test_claude_logged_out_and_bad_output(self):
        value, _ = self.check(CLAUDE, completed(1, out=b'{"loggedIn": false, "authMethod": "none"}'))
        self.assertEqual(value['state'], 'logged_out')
        value, _ = self.check(CLAUDE, completed(0, out=b'Logged in'))
        self.assertEqual(value['state'], 'unknown')
        value, _ = self.check(CLAUDE, completed(0, out=b'{"loggedIn": "yes"}'))
        self.assertEqual(value['state'], 'unknown')

    def test_timeout_is_unknown(self):
        with patch('clearwrite.model_cli.subprocess.run', side_effect=subprocess.TimeoutExpired('x', 10)):
            self.assertEqual(login_status(CODEX)['state'], 'unknown')

    def test_status_runs_without_inherited_keys_or_stdin(self):
        keys = {'ANTHROPIC_API_KEY': 'k', 'OPENAI_API_KEY': 'k', 'CLAUDE_CODE_OAUTH_TOKEN': 'k'}
        with patch.dict(os.environ, keys), patch('clearwrite.model_cli.subprocess.run',
                                                 return_value=completed(1, err=b'Not logged in')) as run:
            login_status(CODEX)
        kwargs = run.call_args.kwargs
        self.assertFalse(set(keys) & set(kwargs['env']))
        self.assertIs(kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(kwargs['timeout'], 10)


class ConnectionCheckTests(unittest.TestCase):
    def run_check(self, infos, logins):
        with patch('clearwrite.model_cli.cli_info', side_effect=lambda name: infos[name]) as discover, \
             patch('clearwrite.model_cli.login_status', side_effect=lambda info: logins[info.backend]):
            result = connection_check()
            return {e['id']: e for e in result['backends']}, result

    def test_next_step_for_each_state(self):
        old = CLIInfo('claude', ('claude-fixture',), '0.1', supported=False)
        entries, result = self.run_check({'codex': None, 'claude': old}, {})
        system = 'windows' if os.name == 'nt' else 'other'
        self.assertEqual(entries['codex']['action'], 'install')
        self.assertEqual(entries['codex']['command'], SETUP['codex']['install'][system])
        self.assertEqual(entries['claude']['action'], 'update')
        self.assertEqual(entries['claude']['command'], 'claude update')
        self.assertEqual(result['model_requests'], 0)
        self.assertFalse(result['prose_sent'])
        self.assertFalse(result['credentials_read_by_clearwrite'])

    def test_logged_out_and_non_subscription_get_login_command(self):
        entries, _ = self.run_check({'codex': CODEX, 'claude': CLAUDE},
                                    {'codex': {'state': 'logged_out', 'method': 'none'},
                                     'claude': {'state': 'logged_in', 'method': 'not_subscription'}})
        self.assertEqual((entries['codex']['action'], entries['codex']['command']), ('login', 'codex login'))
        self.assertEqual((entries['claude']['action'], entries['claude']['command']), ('login', 'claude auth login'))
        self.assertIn('API 요금', entries['claude']['message'])

    def test_default_prefers_a_signed_in_backend(self):
        entries, result = self.run_check({'codex': CODEX, 'claude': CLAUDE},
                                         {'codex': {'state': 'logged_out', 'method': 'none'},
                                          'claude': {'state': 'logged_in', 'method': 'subscription'}})
        self.assertEqual(result['default_backend'], 'claude')
        self.assertIsNone(entries['claude']['action'])
        self.assertIn('구독 계정', entries['claude']['message'])

    def test_check_clears_discovery_cache(self):
        model_cli.cli_info.cache_clear()
        with patch('clearwrite.model_cli._native_candidates', return_value=[]) as candidates:
            connection_check()
            connection_check()
        self.assertEqual(candidates.call_count, 4)

    def test_setup_commands_are_fixed_strings(self):
        for backend, setup in SETUP.items():
            self.assertTrue(setup['docs'].startswith('https://'))
            for command in (*setup['install'].values(), setup['update'], setup['login']):
                self.assertIsInstance(command, str)
                self.assertTrue(command)
        # Pinned to the official READMEs so an edit cannot silently point users elsewhere.
        self.assertEqual(SETUP['codex']['install'], {
            'windows': 'powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"',
            'other': 'npm install -g @openai/codex'})
        self.assertEqual(SETUP['claude']['install'], {
            'windows': 'irm https://claude.ai/install.ps1 | iex',
            'other': 'curl -fsSL https://claude.ai/install.sh | bash'})
        self.assertEqual((SETUP['codex']['login'], SETUP['claude']['login']), ('codex login', 'claude auth login'))


class ModelMenuTests(unittest.TestCase):
    FAKE = CLIInfo('codex', (sys.executable, str(ROOT / 'tests/fixtures/fake_codex_app_server.py')), 'fake')

    def models(self, mode, timeout=10):
        with patch.dict(os.environ, {'FAKE_APP_SERVER_MODE': mode}):
            return codex_models(self.FAKE, timeout=timeout)

    def test_lists_visible_valid_models_across_pages(self):
        models = self.models('ok')
        self.assertEqual([m['id'] for m in models], ['model-a', 'model-b'])
        self.assertEqual(models[1], {'id': 'model-b', 'label': 'model-b', 'default': True})

    def test_failures_return_none(self):
        for mode, timeout in (('crash', 10), ('error', 10), ('silent', 1)):
            with self.subTest(mode=mode):
                started = time.monotonic()
                self.assertIsNone(self.models(mode, timeout))
                self.assertLess(time.monotonic() - started, timeout + 4)

    def test_reader_thread_failure_still_cleans_up(self):
        original, calls = threading.Thread.start, []
        def start_once_failing(thread):
            calls.append(thread)
            if len(calls) == 1:  # only the reader fails; cleanup may still use threads
                raise RuntimeError('no threads')
            return original(thread)
        with patch('clearwrite.model_cli.threading.Thread.start', start_once_failing), \
             patch('clearwrite.model_cli._terminate', wraps=model_cli._terminate) as terminate:
            self.assertIsNone(self.models('ok'))
        terminate.assert_called_once()

    def test_custom_sentinel_cannot_be_a_listed_model(self):
        # The menu's free-text sentinel starts with '_', which the model-name rule rejects.
        self.assertIsNone(model_cli.MODEL_NAME.fullmatch('__custom__'))

    def test_missing_program_returns_none(self):
        self.assertIsNone(codex_models(CLIInfo('codex', (str(ROOT / 'no-such-codex.exe'),), '')))

    def test_codex_falls_back_without_list_and_claude_uses_aliases(self):
        with patch('clearwrite.model_cli.codex_models', return_value=None):
            codex = model_options(CODEX)
        self.assertEqual((codex['source'], codex['models']), ('none', []))
        self.assertIn('직접 입력', codex['note'])
        claude = model_options(CLAUDE)
        self.assertEqual(claude['source'], 'aliases')
        self.assertEqual([m['id'] for m in claude['models']], ['fable', 'opus', 'sonnet'])

    def test_check_attaches_menu_only_for_ready_backends(self):
        with patch('clearwrite.model_cli.cli_info', side_effect=lambda name: {'codex': CODEX, 'claude': None}[name]), \
             patch('clearwrite.model_cli.login_status', return_value={'state': 'logged_in', 'method': 'subscription'}), \
             patch('clearwrite.model_cli.codex_models', return_value=[{'id': 'm', 'label': 'M', 'default': False}]):
            entries = {e['id']: e for e in connection_check()['backends']}
        self.assertEqual(entries['codex']['model_options']['models'][0]['id'], 'm')
        self.assertEqual(entries['claude']['model_options'], {'source': 'none', 'models': []})


class ConnectionEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)

    def get(self, path, headers):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            connection.request('GET', path, headers=headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_requires_token(self):
        with patch('clearwrite.ui.connection_check') as check:
            for token in ('', 'invalid-token', self.server.token + 'x'):
                status, _ = self.get('/api/connection', {'X-ClearWrite-Token': token})
                self.assertEqual(status, 403)
        check.assert_not_called()

    def test_returns_check(self):
        fake = {'backends': [], 'model_requests': 0, 'prose_sent': False,
                'credentials_read_by_clearwrite': False, 'default_backend': 'codex'}
        with patch('clearwrite.ui.connection_check', return_value=fake):
            status, body = self.get('/api/connection', {'X-ClearWrite-Token': self.server.token})
        self.assertEqual((status, body), (200, fake))

    def test_page_has_button_and_report(self):
        page = (ROOT / 'src/clearwrite/web/index.html').read_text(encoding='utf-8')
        script = (ROOT / 'src/clearwrite/web/app.js').read_text(encoding='utf-8')
        self.assertIn('id="check-connection"', page)
        self.assertIn('id="connection-report"', page)
        self.assertIn("api('/api/connection')", script)
        self.assertIn("$('check-connection').onclick=() => checkConnection(false)", script)
        self.assertIn('id="model-choice"', page)
        self.assertIn("['__custom__','직접 입력…']", script)
        self.assertIn("['','CLI 기본 모델']", script)
        self.assertIn('state.models[state.lastBackend]=', script)
        self.assertIn('if (state.checked) return;', script)
        self.assertNotIn('innerHTML', script)


if __name__ == '__main__':
    unittest.main()
