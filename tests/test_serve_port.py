"""serve on a fixed port: a port another program holds is an error, never a silent second listener."""
# ruff: noqa: E402
from __future__ import annotations
import contextlib
import io
from pathlib import Path
import socket
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from clearwrite import cli
from clearwrite.core import InputError
from clearwrite.ui import PortInUse, Server


def holder(reuse: bool) -> socket.socket:
    sock = socket.socket()
    if reuse:
        # Programs that set SO_REUSEADDR used to let a second ClearWrite bind on Windows.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('127.0.0.1', 0))
    sock.listen()
    return sock


class FixedPortTests(unittest.TestCase):
    def test_busy_port_raises_a_clear_error(self):
        for reuse in (False, True):
            with self.subTest(reuse=reuse), contextlib.closing(holder(reuse)) as sock:
                port = sock.getsockname()[1]
                with self.assertRaises(PortInUse) as caught:
                    Server(port)
                self.assertIsInstance(caught.exception, InputError)
                self.assertIn(f'{port}번 포트', str(caught.exception))
                self.assertIn('--port 0', str(caught.exception))

    def test_second_clearwrite_on_the_same_port_fails(self):
        with Server(0) as first:
            with self.assertRaises(PortInUse):
                Server(first.server_port)

    def test_port_is_free_again_after_close(self):
        first = Server(0)
        port = first.server_port
        first.server_close()
        with Server(port) as again:
            self.assertEqual(again.server_port, port)

    def test_automatic_port_still_works(self):
        with Server(0) as server:
            self.assertGreater(server.server_port, 0)
            self.assertEqual(server.origin, f'http://127.0.0.1:{server.server_port}')

    def test_cli_serve_exits_3_with_the_message(self):
        with contextlib.closing(holder(True)) as sock:
            port = sock.getsockname()[1]
            if port < 1024:
                self.skipTest('ephemeral port below the CLI range')
            err = io.StringIO()
            # If a regression let the server bind, serve_forever would block the suite; fail instead.
            with mock.patch.object(Server, 'serve_forever', side_effect=AssertionError('served on a busy port')), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(['serve', '--port', str(port)])
            self.assertEqual(code, 3)
            self.assertIn(f'{port}번 포트', err.getvalue())


if __name__ == '__main__':
    unittest.main()
