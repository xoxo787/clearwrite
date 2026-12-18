"""Fake `codex app-server` speaking the v2 JSON-RPC lines used by the model menu. Test-only."""
import json
import os
import sys
import time

mode = os.environ.get('FAKE_APP_SERVER_MODE', 'ok')
if sys.argv[1:] != ['app-server']:
    sys.exit(2)
if mode == 'crash':
    sys.exit(1)
pages = [
    {'data': [{'id': 'a', 'model': 'model-a', 'displayName': 'Model A', 'isDefault': False, 'hidden': False},
              {'id': 'h', 'model': 'model-hidden', 'displayName': 'Hidden', 'isDefault': False, 'hidden': True},
              {'id': 'bad', 'model': '--bad option', 'displayName': 'Bad', 'isDefault': False, 'hidden': False},
              'not-an-object'],
     'nextCursor': 'page2'},
    {'data': [{'id': 'b', 'model': 'model-b', 'displayName': '', 'isDefault': True, 'hidden': False},
              {'id': 'a', 'model': 'model-a', 'displayName': 'Model A again', 'isDefault': False, 'hidden': False}],
     'nextCursor': None},
]
for line in sys.stdin:
    message = json.loads(line)
    if mode == 'silent':
        time.sleep(30)
    if message.get('method') == 'initialize':
        print('not json')
        print(json.dumps({'method': 'note', 'params': {}}))
        print(json.dumps({'id': message['id'], 'result': {'userAgent': 'fake'}}), flush=True)
    elif message.get('method') == 'model/list':
        if mode == 'error':
            print(json.dumps({'id': message['id'], 'error': {'code': -32601, 'message': 'no'}}), flush=True)
            continue
        page = pages[1] if message['params'].get('cursor') == 'page2' else pages[0]
        print(json.dumps({'id': message['id'], 'result': page}), flush=True)
