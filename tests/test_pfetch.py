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
CLI = str(ROOT / 'pfetch')
FIXTURES = ROOT / 'tests' / 'fixtures'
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
elif url.startswith('https://github.com/'):
    if os.environ.get('TEST_PINNED_FAIL'):
        sys.exit(7)
    output.write_text(os.environ.get('TEST_PINNED_HTML', '<html></html>'))
    print(os.environ.get('TEST_PINNED_STATUS', '200'), end='')
elif 'linkedin.com/' in url:
    if os.environ.get('TEST_LINKEDIN_FAIL'):
        sys.exit(7)
    output.write_text(os.environ.get('TEST_LINKEDIN_BODY', ''))
    print(os.environ.get('TEST_LINKEDIN_STATUS', '200'), end='')
elif url.startswith('https://avatars.githubusercontent.com/'):
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    pixels = b'\0\xff\0\0\0\xff\0\0\0\0\xff\xff\xff\xff'
    output.write_bytes(b'\x89PNG\r\n\x1a\n' +
                      chunk(b'IHDR', struct.pack('!2I5B', 2, 2, 8, 2, 0, 0, 0)) +
                      chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))
else:
    if os.environ.get('TEST_WEBSITE_FAIL'):
        sys.exit(7)
    output.write_text(os.environ.get('TEST_WEBSITE_BODY', ''))
    print(os.environ.get('TEST_WEBSITE_STATUS', '200'), end='')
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
                    'KITTY_WINDOW_ID', 'ITERM_SESSION_ID', 'TEST_PINNED_HTML',
                    'TEST_PINNED_STATUS', 'TEST_PINNED_FAIL', 'TEST_LINKEDIN_BODY',
                    'TEST_LINKEDIN_STATUS', 'TEST_LINKEDIN_FAIL', 'TEST_WEBSITE_BODY',
                    'TEST_WEBSITE_STATUS', 'TEST_WEBSITE_FAIL'):
            self.env.pop(key, None)
        self.script('curl', CURL)
        self.script('chafa', CHAFA)
        self.script('tput', '#!/bin/sh\ncase "$1" in cols) echo "${TEST_COLS:-100}";; lines) echo 40;; esac\n')

    def script(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)

    def fixture(self, name):
        return (FIXTURES / name).read_text()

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
        self.assertIn('Usage:', self.run_cli('--help').stdout)
        self.assertEqual(self.run_cli('--version').stdout.strip(), 'pfetch 0.2.0')
        self.assertEqual(self.requests(), [])

    def test_profile_url_json_cache_and_refresh(self):
        first = self.run_cli('https://github.com/Octocat/', '--json')
        self.assert_success(first)
        data = json.loads(first.stdout)
        self.assertEqual({key: data[key] for key in PROFILE}, PROFILE)
        self.assertEqual(data['pinned_repos'], [])
        self.assert_success(self.run_cli('octocat', '--json'))
        self.assertEqual(len(self.requests()), 2)
        self.assert_success(self.run_cli('octocat', '--refresh', '--json'))
        self.assertEqual(len(self.requests()), 4)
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
        self.assertEqual(len(self.requests()), 2)

    def test_expired_cache_fetches_again(self):
        self.assert_success(self.run_cli('octocat'))
        self.assert_success(self.run_cli('octocat', PFETCH_CACHE_TTL='0'))
        self.assertEqual(len(self.requests()), 4)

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
                     ['octocat', '--offline', '--refresh'], ['linkedin', 'someone'],
                     ['show'], ['export', 'octocat'], ['octocat', '--html', 'out.html'],
                     ['export', 'octocat', '--html', 'out.html', '--json'],
                     ['show', 'octocat', '--linkedin', 'https://www.linkedin.com/in/x',
                      '--linkedin-json', 'li.json'],
                     ['octocat', '--website', 'https://example.com'],
                     ['linkedin', 'https://www.linkedin.com/company/acme'],
                     ['website', 'ftp://example.com']]:
            with self.subTest(args=args):
                self.assertNotEqual(self.run_cli(*args).returncode, 0)
        self.assertEqual(self.requests(), [])

    def test_redirected_output_disables_images_even_when_forced(self):
        result = self.run_cli('octocat', '--image', 'sixel')
        self.assert_success(result)
        self.assertNotIn('\x1b', result.stdout)
        self.assertEqual(len(self.requests()), 2)
        self.assertFalse(Path(self.env['TEST_CHAFA_LOG']).exists())

    def test_tty_ascii_side_by_side_and_avatar_cache(self):
        result = self.run_cli('octocat', '--image', 'ascii', tty=True)
        self.assert_success(result)
        self.assertIn('.--.', result.stdout.splitlines()[0])
        self.assertIn('The Octocat', result.stdout.splitlines()[0])
        self.assertNotIn('\x1b', result.stdout)
        self.assertEqual(len(self.requests()), 3)
        again = self.run_cli('octocat', '--image', 'ascii', '--offline', tty=True)
        self.assert_success(again)
        self.assertIn('.--.', again.stdout)
        self.assertEqual(len(self.requests()), 3)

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
        self.assertEqual(len(requests), 3)
        self.assertTrue(requests[0]['authenticated'])
        self.assertFalse(requests[1]['authenticated'])
        self.assertFalse(requests[2]['authenticated'])
        self.assertEqual(requests[1]['url'], 'https://github.com/octocat')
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

    def test_github_terminal_includes_contact_and_pinned_repos(self):
        body = dict(PROFILE, email='octocat@example.com', twitter_username='octocat')
        pinned_html = self.fixture('github_pinned.html')
        result = self.run_cli('octocat', TEST_BODY=json.dumps(body), TEST_PINNED_HTML=pinned_html)
        self.assert_success(result)
        output = result.stdout
        self.assertIn('Email:     octocat@example.com', output)
        self.assertIn('Twitter:   @octocat', output)
        self.assertIn('Pinned repos:', output)
        self.assertIn('  pfetch-demo (Bash, 42 stars)', output)
        self.assertIn('    Profile fetcher demo', output)
        self.assertIn('    https://github.com/octocat/pfetch-demo', output)
        self.assertIn('  second-pin (Python, 1200 stars)', output)

        result = self.run_cli('octocat', '--json', TEST_BODY=json.dumps(body),
                              TEST_PINNED_HTML=pinned_html)
        self.assert_success(result)
        data = json.loads(result.stdout)
        self.assertEqual(data['email'], 'octocat@example.com')
        self.assertEqual(data['twitter_username'], 'octocat')
        self.assertEqual(data['pinned_repos'], [
            {'name': 'pfetch-demo', 'description': 'Profile fetcher demo',
             'language': 'Bash', 'stars': 42,
             'url': 'https://github.com/octocat/pfetch-demo'},
            {'name': 'second-pin', 'description': 'Second pinned repository',
             'language': 'Python', 'stars': 1200,
             'url': 'https://github.com/octocat/second-pin'},
        ])

    def test_pinned_fetch_failure_is_nonfatal(self):
        for changes in ({'TEST_PINNED_STATUS': '500'}, {'TEST_PINNED_FAIL': '1'}):
            with self.subTest(changes=changes):
                cache = self.base / f"cache-{'-'.join(changes.values())}"
                env_changes = dict(changes, XDG_CACHE_HOME=str(cache))
                result = self.run_cli('octocat', **env_changes)
                self.assert_success(result)
                self.assertIn('pinned', result.stderr)
                self.assertIn('The Octocat', result.stdout)
                self.assertNotIn('Pinned repos:', result.stdout)
                result = self.run_cli('octocat', '--json', **env_changes)
                self.assert_success(result)
                self.assertEqual(json.loads(result.stdout)['pinned_repos'], [])

    def test_linkedin_profile_terminal_and_json(self):
        body = self.fixture('linkedin.html')
        result = self.run_cli('linkedin', 'https://www.linkedin.com/in/janedoe/',
                              TEST_LINKEDIN_BODY=body)
        self.assert_success(result)
        output = result.stdout
        for expected in [
            'Jane Doe',
            'Headline:  Staff Engineer at Acme Corp',
            'Location:  Berlin, Germany',
            'About:     Jane builds distributed systems and developer tools.',
            'Staff Engineer at Acme Corp (Jan 2021 - Present)',
            'Software Engineer at Beta Labs (2016 - 2020)',
            'M.Sc. Computer Science, TU Berlin (2014 - 2016)',
            'Email:     jane@example.com',
            'Phone:     +49 30 123456',
            'Website:   https://janedoe.dev',
            'Link:      https://github.com/janedoe',
            'LinkedIn:  https://www.linkedin.com/in/janedoe',
        ]:
            self.assertIn(expected, output)
        requests = self.requests()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]['url'], 'https://www.linkedin.com/in/janedoe')
        self.assertFalse(requests[0]['authenticated'])

        result = self.run_cli('linkedin', 'linkedin.com/in/janedoe', '--json',
                              TEST_LINKEDIN_BODY=body)
        self.assert_success(result)
        data = json.loads(result.stdout)
        self.assertEqual(data['name'], 'Jane Doe')
        self.assertEqual(data['headline'], 'Staff Engineer at Acme Corp')
        self.assertEqual(data['location'], 'Berlin, Germany')
        self.assertEqual(data['about'], 'Jane builds distributed systems and developer tools.')
        self.assertEqual([entry['organization'] for entry in data['experiences']],
                         ['Acme Corp', 'Beta Labs'])
        self.assertEqual(data['experiences'][0]['dates'], 'Jan 2021 - Present')
        self.assertEqual(data['experiences'][0]['description'],
                         'Lead the platform reliability team.')
        self.assertEqual(data['education'],
                         [{'school': 'TU Berlin', 'degree': 'M.Sc. Computer Science',
                           'dates': '2014 - 2016'}])
        self.assertEqual(data['email'], 'jane@example.com')
        self.assertEqual(data['phone'], '+49 30 123456')
        self.assertEqual(data['website'], 'https://janedoe.dev')
        self.assertEqual(sorted(data['links']),
                         ['https://github.com/janedoe', 'https://twitter.com/janedoe'])
        self.assertEqual(data['url'], 'https://www.linkedin.com/in/janedoe')

    def test_linkedin_failures_are_explicit(self):
        url = 'https://www.linkedin.com/in/janedoe'
        cases = [
            ({'TEST_LINKEDIN_STATUS': '999'}, 'denied'),
            ({'TEST_LINKEDIN_STATUS': '404'}, 'not found'),
            ({'TEST_LINKEDIN_FAIL': '1'}, 'request failed'),
            ({'TEST_LINKEDIN_BODY': '<html><body>Sign in to LinkedIn</body></html>'}, 'public profile'),
            ({'TEST_LINKEDIN_BODY': '<html><body>nothing here</body></html>'}, 'public profile'),
        ]
        for changes, message in cases:
            with self.subTest(changes=changes):
                result = self.run_cli('linkedin', url, **changes)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertIn('pfetch:', result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_website_terminal_and_json(self):
        body = self.fixture('website.html')
        result = self.run_cli('website', 'https://example.dev', TEST_WEBSITE_BODY=body)
        self.assert_success(result)
        output = result.stdout
        for expected in [
            'Website:     https://example.dev',
            'Title:       Example Dev',
            'Description: Personal site of Example Dev.',
            'hello@example.dev',
            '+1 555 0199',
            '  - https://github.com/example',
            '  - https://www.linkedin.com/in/example',
            '  - https://example.dev/contact',
            '  - https://example.dev/about',
        ]:
            self.assertIn(expected, output)

        result = self.run_cli('website', 'example.dev', '--json', TEST_WEBSITE_BODY=body)
        self.assert_success(result)
        data = json.loads(result.stdout)
        self.assertEqual(data['url'], 'https://example.dev')
        self.assertEqual(data['title'], 'Example Dev')
        self.assertEqual(data['description'], 'Personal site of Example Dev.')
        self.assertEqual(data['emails'], ['hello@example.dev'])
        self.assertEqual(data['phones'], ['+1 555 0199'])
        self.assertEqual(sorted(data['social']), [
            'https://github.com/example',
            'https://twitter.com/example',
            'https://www.linkedin.com/in/example',
        ])
        self.assertEqual(sorted(data['pages']),
                         ['https://example.dev/about', 'https://example.dev/contact'])

        result = self.run_cli('website', 'https://example.dev', TEST_WEBSITE_STATUS='500')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('website returned HTTP 500', result.stderr)
        result = self.run_cli('website', 'https://example.dev', TEST_WEBSITE_FAIL='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('website request failed', result.stderr)

    def test_show_merges_sources_and_json(self):
        env = dict(
            TEST_BODY=json.dumps(dict(PROFILE, email='octocat@example.com')),
            TEST_PINNED_HTML=self.fixture('github_pinned.html'),
            TEST_LINKEDIN_BODY=self.fixture('linkedin.html'),
            TEST_WEBSITE_BODY=self.fixture('website.html'),
        )
        result = self.run_cli('show', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe',
                              '--website', 'https://example.dev', **env)
        self.assert_success(result)
        output = result.stdout
        for expected in [
            'The Octocat @octocat', 'Email:     octocat@example.com', 'Pinned repos:',
            'pfetch-demo', 'Jane Doe', 'Staff Engineer at Acme Corp',
            'M.Sc. Computer Science, TU Berlin', 'Example Dev',
            'https://example.dev/contact',
        ]:
            self.assertIn(expected, output)

        result = self.run_cli('show', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe',
                              '--website', 'https://example.dev', '--json', **env)
        self.assert_success(result)
        document = json.loads(result.stdout)
        self.assertEqual(set(document), {'github', 'linkedin', 'website'})
        self.assertEqual(document['github']['pinned_repos'][0]['name'], 'pfetch-demo')
        self.assertEqual(document['linkedin']['name'], 'Jane Doe')
        self.assertEqual(document['website']['title'], 'Example Dev')

    def test_show_linkedin_json_fallback_and_offline(self):
        linkedin_json = str(FIXTURES / 'linkedin.json')
        result = self.run_cli('show', 'octocat', '--linkedin-json', linkedin_json, '--json')
        self.assert_success(result)
        document = json.loads(result.stdout)
        self.assertEqual(document['linkedin']['name'], 'Grace Hopper')
        self.assertEqual(document['linkedin']['experiences'][0]['organization'], 'US Navy')
        self.assertEqual([request['url'] for request in self.requests()],
                         ['https://api.github.com/users/octocat', 'https://github.com/octocat'])
        self.assertNotIn('linkedin.com/in', ' '.join(r['url'] for r in self.requests()))

        result = self.run_cli('linkedin', '--linkedin-json', linkedin_json)
        self.assert_success(result)
        self.assertIn('Grace Hopper', result.stdout)
        self.assertIn('Rear Admiral at US Navy (1943 - 1986)', result.stdout)

        # Cached GitHub plus --offline must not touch linkedin.com.
        self.assert_success(self.run_cli('show', 'octocat'))
        before = len(self.requests())
        result = self.run_cli('show', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe', '--offline')
        self.assert_success(result)
        self.assertIn('skipping LinkedIn lookup', result.stderr)
        self.assertEqual(len(self.requests()), before)

    def test_show_continues_when_optional_sources_fail(self):
        linkedin_json = str(FIXTURES / 'linkedin.json')
        result = self.run_cli('show', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe',
                              '--website', 'https://example.dev',
                              TEST_LINKEDIN_STATUS='999', TEST_WEBSITE_STATUS='500')
        self.assert_success(result)
        self.assertIn('The Octocat', result.stdout)
        self.assertNotIn('Jane Doe', result.stdout)
        self.assertIn('continuing without LinkedIn data', result.stderr)
        self.assertIn('continuing without website data', result.stderr)

        result = self.run_cli('show', 'octocat', '--linkedin-json', linkedin_json,
                              '--website', 'https://example.dev', TEST_WEBSITE_STATUS='500')
        self.assert_success(result)
        self.assertIn('Grace Hopper', result.stdout)
        self.assertIn('continuing without website data', result.stderr)

        bad = self.base / 'bad.json'
        bad.write_text('not json')
        result = self.run_cli('show', 'octocat', '--linkedin-json', str(bad))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not valid JSON', result.stderr)

    def assert_self_contained_html(self, document):
        lowered = document.lower()
        self.assertIn('<style>', lowered)
        self.assertNotIn('<script', lowered)
        self.assertNotIn('<link', lowered)
        self.assertNotIn('<img', lowered)
        self.assertNotIn('src=', lowered)
        self.assertNotIn('@import', lowered)
        self.assertNotRegex(lowered, r'url\(\s*["\']?https?://')

    def test_export_writes_self_contained_html(self):
        env = dict(
            TEST_BODY=json.dumps(dict(PROFILE, email='octocat@example.com')),
            TEST_PINNED_HTML=self.fixture('github_pinned.html'),
            TEST_LINKEDIN_BODY=self.fixture('linkedin.html'),
            TEST_WEBSITE_BODY=self.fixture('website.html'),
        )
        output = self.base / 'profile.html'
        result = self.run_cli('export', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe',
                              '--website', 'https://example.dev',
                              '--html', str(output), **env)
        self.assert_success(result)
        self.assertIn(f'wrote {output}', result.stdout)
        document = output.read_text()
        for expected in ['The Octocat', 'octocat@example.com', 'Staff Engineer at Acme Corp',
                         'M.Sc. Computer Science', 'pfetch-demo', 'Profile fetcher demo',
                         'Bash', '42 stars', 'Example Dev', 'hello@example.dev',
                         'https://example.dev/contact', 'rel="noopener noreferrer"']:
            self.assertIn(expected, document)
        self.assert_self_contained_html(document)

        partial = self.base / 'partial.html'
        result = self.run_cli('export', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe',
                              '--html', str(partial), TEST_LINKEDIN_STATUS='403')
        self.assert_success(result)
        self.assertIn('The Octocat', partial.read_text())
        self.assertIn('continuing without LinkedIn data', result.stderr)
        self.assert_self_contained_html(partial.read_text())

    def test_export_escapes_untrusted_text(self):
        evil = self.base / 'evil.json'
        evil.write_text(json.dumps({
            'name': 'Evil <b>',
            'headline': 'Hi \x1b[31m <script>alert(1)</script>',
        }))
        result = self.run_cli('show', 'octocat', '--linkedin-json', str(evil), '--json')
        self.assert_success(result)
        document = json.loads(result.stdout)
        self.assertNotIn('\x1b', document['linkedin']['headline'])

        output = self.base / 'evil.html'
        result = self.run_cli('export', 'octocat', '--linkedin-json', str(evil),
                              '--html', str(output))
        self.assert_success(result)
        html_text = output.read_text()
        self.assertNotIn('<script', html_text.lower())
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html_text)
        self.assertIn('Evil &lt;b&gt;', html_text)
        self.assert_self_contained_html(html_text)


if __name__ == '__main__':
    unittest.main()
