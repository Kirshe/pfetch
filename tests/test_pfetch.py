"""End-to-end CLI tests. No external requests or permanent cache writes."""
import errno
import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = str(ROOT / "pfetch")
PROFILE = {
    "id": 1, "login": "octocat", "name": "The Octocat", "bio": "Hello world",
    "company": "@github", "location": "San Francisco", "blog": "https://github.blog",
    "public_repos": 8, "followers": 100, "following": 9,
    "created_at": "2011-01-25T18:44:36Z",
    "avatar_url": "https://avatars.githubusercontent.com/u/1?v=4",
}

CURL = r'''#!/usr/bin/env python3
import json, os, pathlib, struct, sys, zlib
args = sys.argv[1:]
url = args[-1]
header = sys.stdin.read() if '@-' in args else ''
with open(os.environ['TEST_LOG'], 'a') as f:
    f.write(json.dumps({'url': url, 'args': args, 'authenticated': 'Authorization:' in header}) + '\n')
if os.environ.get('TEST_CURL_FAIL'):
    sys.exit(7)
output = pathlib.Path(args[args.index('--output') + 1])
if 'api.github.com' in url:
    output.write_text(os.environ.get('TEST_BODY', '{}'))
    print(os.environ.get('TEST_STATUS', '200'), end='')
else:
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    pixels = b'\0\xff\0\0\0\xff\0\0\0\0\xff\xff\xff\xff'
    output.write_bytes(b'\x89PNG\r\n\x1a\n' +
                      chunk(b'IHDR', struct.pack('!2I5B', 2, 2, 8, 2, 0, 0, 0)) +
                      chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))
'''

CHAFA = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ['TEST_CHAFA_LOG'], 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + '\n')
if os.environ.get('TEST_CHAFA_FAIL'):
    sys.exit(2)
if 'sixels' in sys.argv:
    print('\x1bPq#0;2;100;0;0~\x1b\\', end='')
else:
    print('  .--.\n (o  o)\n  ----')
'''


class PfetchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}',
                        XDG_CACHE_HOME=str(self.base / 'cache'), TERM='xterm-256color',
                        TEST_BODY=json.dumps(PROFILE), TEST_LOG=str(self.base / 'http.log'),
                        TEST_CHAFA_LOG=str(self.base / 'chafa.log'))
        for key in ('GITHUB_TOKEN', 'PFETCH_CACHE_TTL', 'TEST_STATUS', 'TEST_CURL_FAIL',
                    'TEST_CHAFA_FAIL', 'NO_COLOR', 'TMUX', 'STY', 'TERM_PROGRAM',
                    'KITTY_WINDOW_ID', 'ITERM_SESSION_ID'):
            self.env.pop(key, None)
        self.script('curl', CURL)
        self.script('chafa', CHAFA)
        self.script('tput', '#!/bin/sh\ncase "$1" in cols) echo "${TEST_COLS:-100}";; lines) echo 40;; esac\n')

    def script(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)

    def run_cli(self, *args, tty=False, **changes):
        env = dict(self.env, **changes)
        if not tty:
            return subprocess.run([CLI, *args], env=env, capture_output=True, text=True, timeout=10)
        master, slave = pty.openpty()
        proc = subprocess.Popen([CLI, *args], env=env, stdin=subprocess.DEVNULL,
                                stdout=slave, stderr=subprocess.PIPE)
        os.close(slave)
        output = bytearray()
        deadline = time.monotonic() + 10
        try:
            while True:
                if time.monotonic() > deadline:
                    proc.kill()
                    self.fail('terminal test timed out')
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError as exc:
                        if exc.errno == errno.EIO:
                            break
                        raise
                    if not chunk:
                        break
                    output.extend(chunk)
            _, err = proc.communicate(timeout=2)
        finally:
            os.close(master)
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        return subprocess.CompletedProcess(proc.args, proc.returncode, output.decode(), err.decode())

    def requests(self):
        path = Path(self.env['TEST_LOG'])
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_help_and_version_need_no_network(self):
        self.assertIn('Usage: pfetch', self.run_cli('--help').stdout)
        self.assertEqual(self.run_cli('--version').stdout.strip(), 'pfetch 0.1.0')
        self.assertEqual(self.requests(), [])

    def test_profile_url_json_cache_and_refresh(self):
        first = self.run_cli('https://github.com/Octocat/', '--json')
        self.assert_success(first)
        self.assertEqual(json.loads(first.stdout), PROFILE)
        self.assert_success(self.run_cli('octocat', '--json'))
        self.assertEqual(len(self.requests()), 1)
        self.assert_success(self.run_cli('octocat', '--refresh', '--json'))
        self.assertEqual(len(self.requests()), 2)
        self.assertEqual(self.requests()[0]['url'], 'https://api.github.com/users/octocat')

    def test_offline_uses_cache_without_network(self):
        missing = self.run_cli('octocat', '--offline')
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('no cached profile', missing.stderr)
        self.assert_success(self.run_cli('octocat'))
        result = self.run_cli('octocat', '--offline', TEST_CURL_FAIL='1')
        self.assert_success(result)
        self.assertIn('may be stale', result.stderr)
        self.assertIn('The Octocat @octocat', result.stdout)
        self.assertEqual(len(self.requests()), 1)

    def test_expired_cache_fetches_again(self):
        self.assert_success(self.run_cli('octocat'))
        self.assert_success(self.run_cli('octocat', PFETCH_CACHE_TTL='0'))
        self.assertEqual(len(self.requests()), 2)

    def test_http_errors_and_malformed_response(self):
        for status, message in [('404', 'not found'), ('401', 'rejected'),
                                ('403', 'rate limit'), ('429', 'rate limit'), ('500', 'HTTP 500')]:
            with self.subTest(status=status):
                result = self.run_cli('octocat', TEST_STATUS=status)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
        result = self.run_cli('octocat', TEST_BODY='not json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('invalid profile', result.stderr)

    def test_failed_refresh_does_not_destroy_cache(self):
        self.assert_success(self.run_cli('octocat'))
        result = self.run_cli('octocat', '--refresh', TEST_CURL_FAIL='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('request failed', result.stderr)
        self.assert_success(self.run_cli('octocat', '--offline'))

    def test_control_characters_are_removed_and_missing_fields_omitted(self):
        body = dict(PROFILE, bio='Hello\x1b[2J\nInjected\x07\u009b', company=None, location='')
        result = self.run_cli('octocat', TEST_BODY=json.dumps(body))
        self.assert_success(result)
        self.assertNotIn('\x1b', result.stdout)
        self.assertNotIn('\x07', result.stdout)
        self.assertNotIn('\u009b', result.stdout)
        self.assertNotIn('Company:', result.stdout)
        self.assertNotIn('Location:', result.stdout)
        self.assertIn('Joined:    2011-01-25', result.stdout)

    def test_invalid_arguments(self):
        for args in [[], ['../oops'], ['https://github.com/octocat/repo'],
                     ['octocat', 'another'], ['octocat', '--image'],
                     ['octocat', '--image', 'bad'], ['octocat', '--wat'],
                     ['octocat', '--offline', '--refresh'], ['linkedin', 'someone']]:
            with self.subTest(args=args):
                self.assertNotEqual(self.run_cli(*args).returncode, 0)
        self.assertEqual(self.requests(), [])

    def test_redirected_output_disables_images_even_when_forced(self):
        result = self.run_cli('octocat', '--image', 'sixel')
        self.assert_success(result)
        self.assertNotIn('\x1b', result.stdout)
        self.assertEqual(len(self.requests()), 1)
        self.assertFalse(Path(self.env['TEST_CHAFA_LOG']).exists())

    def test_tty_ascii_side_by_side_and_avatar_cache(self):
        result = self.run_cli('octocat', '--image', 'ascii', tty=True)
        self.assert_success(result)
        self.assertIn('.--.', result.stdout.splitlines()[0])
        self.assertIn('The Octocat', result.stdout.splitlines()[0])
        self.assertNotIn('\x1b', result.stdout)
        self.assertEqual(len(self.requests()), 2)
        again = self.run_cli('octocat', '--image', 'ascii', '--offline', tty=True)
        self.assert_success(again)
        self.assertIn('.--.', again.stdout)
        self.assertEqual(len(self.requests()), 2)

    def test_sixel_native_stream_and_narrow_layout(self):
        wide = self.run_cli('octocat', '--image', 'sixel', tty=True)
        self.assert_success(wide)
        self.assertIn('\x1bPq', wide.stdout)
        self.assertIn('The Octocat', wide.stdout)
        narrow = self.run_cli('octocat', '--image', 'ascii', tty=True, TEST_COLS='40')
        self.assert_success(narrow)
        self.assertNotIn('The Octocat', narrow.stdout.splitlines()[0])
        self.assertIn('The Octocat', narrow.stdout)

    def test_renderer_failure_and_dumb_terminal_fall_back_to_text(self):
        result = self.run_cli('octocat', tty=True, TEST_CHAFA_FAIL='1')
        self.assert_success(result)
        self.assertIn('The Octocat', result.stdout)
        self.assertIn('rendering failed', result.stderr)
        result = self.run_cli('octocat', tty=True, TERM='dumb')
        self.assert_success(result)
        self.assertNotIn('.--.', result.stdout)

    def test_token_not_in_arguments_or_avatar_headers_or_cache(self):
        token = 'test-secret-token'
        result = self.run_cli('octocat', '--image', 'ascii', tty=True, GITHUB_TOKEN=token)
        self.assert_success(result)
        requests = self.requests()
        self.assertTrue(requests[0]['authenticated'])
        self.assertFalse(requests[1]['authenticated'])
        self.assertNotIn(token, json.dumps(requests))
        for path in (self.base / 'cache').rglob('*'):
            if path.is_file():
                self.assertNotIn(token.encode(), path.read_bytes())

    def test_real_chafa_ascii_and_sixel(self):
        real_chafa = shutil.which('chafa', path=os.environ['PATH'])
        if not real_chafa:
            self.skipTest('chafa is not installed')
        (self.bin / 'chafa').unlink()
        (self.bin / 'chafa').symlink_to(real_chafa)
        for mode in ('ascii', 'sixel', 'auto'):
            with self.subTest(mode=mode):
                result = self.run_cli('octocat', '--image', mode, tty=True)
                self.assert_success(result)
                self.assertIn('The Octocat', result.stdout)
                self.assertNotIn('rendering failed', result.stderr)
                if mode == 'sixel':
                    self.assertIn('\x1bP', result.stdout)
                else:
                    self.assertNotIn('\x1b', result.stdout)

    def test_unicode_wrap_preserves_encoding(self):
        body = dict(PROFILE, bio='界🙂' * 40)
        result = self.run_cli('octocat', '--image', 'ascii', tty=True, TEST_BODY=json.dumps(body))
        self.assert_success(result)
        self.assertIn('界🙂', result.stdout)

    def test_real_chafa_auto_native_graphics(self):
        real_chafa = shutil.which('chafa', path=os.environ['PATH'])
        if not real_chafa:
            self.skipTest('chafa is not installed')
        (self.bin / 'chafa').unlink()
        (self.bin / 'chafa').symlink_to(real_chafa)
        result = self.run_cli('octocat', tty=True, TERM='xterm-kitty')
        self.assert_success(result)
        self.assertIn('\x1b_G', result.stdout)
        self.assertIn('The Octocat', result.stdout)


if __name__ == '__main__':
    unittest.main()
