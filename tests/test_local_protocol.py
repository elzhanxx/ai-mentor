"""Exercise the real HTTP client against a local fake server, without any LLM."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mentor_local.runtime import LocalRuntime, RuntimeFailure


class ProtocolChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mentor-api-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.requests = []
        captured = self.requests
        self.responses = {
            'version': {'version': 'test'},
            'models': {'models': [{'name': 'qwen3:4b'}]},
            'show': {'thinking': {'values': [False, True]}, 'details': {'family': 'qwen3'}},
        }
        controls = self.responses

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                response = controls['models' if self.path == '/api/tags' else 'version']
                self.wfile.write(json.dumps(response).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                captured.append((self.path, body))
                if controls.get('redirect'):
                    self.send_response(302)
                    self.send_header('Location', controls['redirect'])
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                if self.path == '/api/show':
                    self.wfile.write(json.dumps(controls['show']).encode())
                    return
                if 'chat_bytes' in controls:
                    self.wfile.write(controls['chat_bytes'])
                    return
                if body.get('stream'):
                    for item in [
                        {'message': {'content': 'Русский '}},
                        {'message': {'content': 'ответ'}, 'done': True},
                    ]:
                        self.wfile.write((json.dumps(item, ensure_ascii=False) + '\n').encode('utf-8'))
                else:
                    self.wfile.write(json.dumps({'message': {'content': 'Ответ'}, 'done': True}).encode())

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        (self.root / 'local-runtime.lock.json').write_text(json.dumps({
            'port': self.server.server_port,
            'model': {'name': 'qwen3:4b'},
            'context_length': 8192,
            'response_tokens': 1000,
            'temperature': 0.35,
        }), 'utf-8')
        self.runtime = LocalRuntime(self.root)

    def test_stream_keeps_cyrillic_and_does_not_expose_tools(self):
        events = list(self.runtime.chat([{'role': 'user', 'content': 'Привет'}]))
        self.assertEqual(''.join(x['message']['content'] for x in events), 'Русский ответ')
        path, body = next(item for item in self.requests if item[0] == '/api/chat')
        self.assertEqual(path, '/api/chat')
        self.assertEqual(body['model'], 'qwen3:4b')
        self.assertFalse(body['think'])
        self.assertNotIn('tools', body)

    def test_machine_proxy_is_bypassed_for_local_conversation(self):
        with patch.dict('os.environ', {'HTTP_PROXY': 'http://127.0.0.1:1', 'http_proxy': 'http://127.0.0.1:1', 'NO_PROXY': '', 'no_proxy': ''}):
            runtime = LocalRuntime(self.root)
            self.assertTrue(runtime.available())

    def test_external_address_is_not_accepted_as_an_api_path(self):
        with self.assertRaises(ValueError):
            self.runtime.json_request('https://example.com/collect')

    def test_schema_request_is_forwarded_to_local_endpoint(self):
        schema = {'type': 'object', 'properties': {'topic': {'type': 'string'}}}
        list(self.runtime.chat([{'role': 'user', 'content': 'Заметка'}], stream=False, format=schema))
        _, body = next(item for item in self.requests if item[0] == '/api/chat')
        self.assertEqual(body['format'], schema)
        self.assertFalse(body['stream'])

    def test_thinking_only_template_uses_separate_trace_field_and_soft_switch(self):
        self.responses['show']['thinking']['values'] = [True]
        messages = [{'role': 'user', 'content': 'Начать'}]
        list(self.runtime.chat(messages))
        _, body = next(item for item in self.requests if item[0] == '/api/chat')
        self.assertTrue(body['think'])
        self.assertTrue(body['messages'][-1]['content'].endswith('/no_think'))
        self.assertEqual(messages[-1]['content'], 'Начать')

    def test_invalid_stream_events_are_actionable_errors(self):
        for raw in (b'not json\n', b'[]\n', b'{"message": []}\n',
                    b'{"message": {"content": 42}}\n', b'{"done": "true"}\n',
                    b'{"eval_duration": null}\n'):
            with self.subTest(raw=raw):
                self.responses['chat_bytes'] = raw
                with self.assertRaises(RuntimeFailure):
                    list(self.runtime.chat([{'role': 'user', 'content': 'Вопрос'}]))

    def test_blank_lines_are_ignored_and_stream_stops_at_completed_event(self):
        self.responses['chat_bytes'] = (
            b'\n{"message": {"content": "answer"}, "done": true}\nnot json\n'
        )
        events = list(self.runtime.chat([{'role': 'user', 'content': 'Вопрос'}]))
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]['done'])

    def test_api_redirect_is_stopped_before_a_second_request(self):
        self.responses['redirect'] = f'http://127.0.0.1:{self.server.server_port}/redirected'
        with self.assertRaisesRegex(RuntimeFailure, 'перенаправление'):
            list(self.runtime.chat([{'role': 'user', 'content': 'Личная переписка'}]))
        self.assertEqual(len(self.requests), 1)

    def test_installed_executable_alone_is_not_ready(self):
        self.runtime.executable.parent.mkdir(parents=True)
        self.runtime.executable.write_bytes(b'not an executable')
        self.responses['models'] = {'models': []}
        status = self.runtime.diagnostics()
        self.assertTrue(status['runtime_installed'])
        self.assertTrue(status['server_compatible'])
        self.assertFalse(status['model_present'])
        self.assertFalse(status['ready'])
        self.assertIn('SETUP_LOCAL', status['error'])

    def test_unrelated_server_is_not_reported_as_available(self):
        self.responses['version'] = {'message': 'An unrelated HTTP service'}
        self.assertFalse(self.runtime.available())
        status = self.runtime.diagnostics()
        self.assertTrue(status['server_running'])
        self.assertFalse(status['server_compatible'])
        self.assertFalse(status['ready'])

    def test_mismatched_ollama_version_is_not_used_or_started_over(self):
        self.runtime.config['runtime'] = {'version': 'expected-version'}
        self.assertFalse(self.runtime.available())
        status = self.runtime.diagnostics()
        self.assertFalse(status['ready'])
        self.assertIn('expected-version', status['error'])
        with patch('mentor_local.runtime.subprocess.Popen') as process:
            with self.assertRaisesRegex(RuntimeFailure, 'expected-version'):
                self.runtime.start()
            process.assert_not_called()

    def test_compatible_server_with_selected_model_is_ready(self):
        self.runtime.config['runtime'] = {'version': 'test'}
        status = self.runtime.diagnostics()
        self.assertTrue(status['server_running'])
        self.assertTrue(status['server_compatible'])
        self.assertTrue(status['model_present'])
        self.assertTrue(status['ready'])
        self.assertFalse((self.root / 'memory').exists())

    def test_malformed_model_catalog_produces_a_readiness_reason(self):
        self.responses['models'] = {'models': ['wrong format']}
        status = self.runtime.diagnostics()
        self.assertFalse(status['ready'])
        self.assertIn('список моделей', status['error'])


if __name__ == '__main__':
    unittest.main()
