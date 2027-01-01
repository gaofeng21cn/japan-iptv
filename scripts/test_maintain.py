import http.server
import io
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stdout
from unittest.mock import patch
import maintain


class Responses(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/denied.m3u8':
            self.send_response(403)
            self.end_headers()
            return
        body = {
            '/master.m3u8': b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100\ndenied.m3u8\n',
            '/empty.m3u8': b'#EXTM3U\n#EXT-X-TARGETDURATION:5\n',
            '/html.m3u8': b'<html>Just a moment...</html>',
        }[self.path]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class PlaybackFailures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Responses)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def probe(self, path):
        port = self.server.server_port
        real_validate = maintain.validate_public_url

        def allow_fixture(url, *, require_dns=False):
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.port == port:
                return parsed
            return real_validate(url, require_dns=require_dns)

        with patch.dict('os.environ', {'IPTV_HTTP_PROXY': ''}), \
             patch.object(maintain, 'validate_public_url', side_effect=allow_fixture):
            return maintain.probe({'id': 'fixture', 'name': 'fixture',
                                   'url': f'http://127.0.0.1:{port}/{path}'})

    def test_master_200_child_403_is_not_playable(self):
        result = self.probe('master.m3u8')
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'HTTP 403')

    def test_200_empty_playlist_is_not_playable(self):
        self.assertFalse(self.probe('empty.m3u8')['ok'])

    def test_200_html_is_not_playable(self):
        self.assertFalse(self.probe('html.m3u8')['ok'])

    def test_missing_decoder_cannot_report_success(self):
        with patch.object(maintain.shutil, 'which', return_value=None):
            with self.assertRaises(ValueError):
                maintain.media_info(b'not a video')

    def test_channel_audit_counts_labels_without_claiming_playback(self):
        body = (
            '#EXTM3U\n'
            '#EXTINF:-1,NHK G\nhttp://example.test/nhkg\n'
            '#EXTINF:-1,NHK E\nhttp://example.test/nhke\n'
            '#EXTINF:-1,TBS\nhttp://example.test/tbs\n'
        ).encode()
        rows, coverage, hosts, risky = maintain.source_coverage(body)
        self.assertEqual(len(rows), 3)
        self.assertEqual(coverage['NHK G'], 1)
        self.assertEqual(coverage['NHK E'], 1)
        self.assertEqual('example.test' in hosts, True)
        self.assertEqual(risky, 0)

    def test_baseline_audit_does_not_label_http_success_as_playback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'sources.json').write_text(json.dumps([{
                'name': 'fixture', 'url': 'http://fixture.test/list.m3u',
                'kind': 'test', 'enabled': True,
            }]))
            with patch.object(maintain, 'ROOT', root), \
                 patch.object(maintain, 'curl_fetch',
                              return_value=(b'#EXTM3U\n#EXTINF:-1,TBS\nhttp://example.test/tbs\n',
                                             'http://fixture.test/list.m3u')):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(maintain.audit('test'), 0)
            report = json.loads((root / 'reports' / 'baseline-audit.json').read_text())
            self.assertTrue(report['sources'][0]['ok'])
            self.assertIn('not playback', report['scope'])


class UrlSecurityTests(unittest.TestCase):
    def test_rejects_empty_username_password_and_credentials(self):
        for bad in (
            'http://:secret@example.com/live.m3u8',
            'https://user:pass@example.com/live.m3u8',
            'http://user@example.com/live.m3u8',
        ):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    maintain.validate_channels_data({'channels': [{'id': 'c1', 'name': 'C1', 'group': 'G', 'url': bad}]})

    def test_rejects_private_loopback_metadata_and_non_http_schemes(self):
        for bad in (
            'http://127.0.0.1/live.m3u8',
            'http://169.254.169.254/latest/meta-data/',
            'http://10.0.0.1/live.m3u8',
            'http://172.16.0.1/live.m3u8',
            'http://192.168.1.1/live.m3u8',
            'http://0.0.0.0/live.m3u8',
            'http://224.0.0.1/live.m3u8',
            'http://240.0.0.1/live.m3u8',
            'http://[::1]/live.m3u8',
            'http://[::ffff:127.0.0.1]/live.m3u8',
            'http://2130706433/live.m3u8',
            'http://localhost/live.m3u8',
            'file:///etc/passwd',
            'ftp://example.com/live.m3u8',
        ):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    maintain.validate_public_url(bad, require_dns=False)
                with self.assertRaises(ValueError):
                    maintain.validate_channels_data({'channels': [{'id': 'c1', 'name': 'C1', 'group': 'G', 'url': bad}]})

    def test_rejects_dns_resolving_to_private_or_metadata_ip(self):
        for ip in ('127.0.0.1', '169.254.169.254', '10.1.2.3'):
            fake_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 80))]
            with self.subTest(ip=ip), patch.object(maintain.socket, 'getaddrinfo', return_value=fake_info):
                with self.assertRaises(ValueError):
                    maintain.validate_public_url('http://rebind.example/live.m3u8', require_dns=True)
                with self.assertRaises(ValueError):
                    maintain.validate_channels_data({
                        'channels': [{'id': 'c1', 'name': 'C1', 'group': 'G', 'url': 'http://rebind.example/live.m3u8'}]
                    })

    def test_opener_blocks_file_and_ftp_and_redirect_to_internal_or_file(self):
        client = maintain.opener()
        for scheme_url in ('file:///etc/passwd', 'ftp://example.com/test'):
            with self.assertRaises(urllib.error.URLError):
                client.open(scheme_url, timeout=5)

        handler = maintain._SafeRedirectHandler()
        req = urllib.request.Request('https://public.example/live.m3u8')
        for bad_target in ('file:///etc/passwd', 'http://127.0.0.1/secret', 'http://169.254.169.254/'):
            with self.subTest(target=bad_target):
                with self.assertRaises(ValueError):
                    handler.redirect_request(req, None, 302, 'Found', {}, bad_target)

    def test_curl_fetch_sets_proto_max_redirs_and_separator(self):
        fake_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]
        captured = {}

        def fake_run(cmd, capture_output=True):
            captured['cmd'] = cmd
            return subprocess.CompletedProcess(cmd, 0, stdout=b'#EXTM3U\n', stderr=b'')

        with patch.object(maintain.socket, 'getaddrinfo', return_value=fake_info), \
             patch.object(maintain.shutil, 'which', return_value='/usr/bin/curl'), \
             patch.object(maintain.subprocess, 'run', side_effect=fake_run):
            body, _ = maintain.curl_fetch('https://example.com/list.m3u')
        self.assertEqual(body, b'#EXTM3U\n')
        cmd = captured['cmd']
        self.assertIn('--proto', cmd)
        self.assertEqual(cmd[cmd.index('--proto') + 1], '=http,https')
        self.assertIn('--max-redirs', cmd)
        self.assertEqual(cmd[cmd.index('--max-redirs') + 1], '3')
        self.assertEqual(cmd[-2:], ['--', 'https://example.com/list.m3u'])


if __name__ == '__main__':
    unittest.main()
