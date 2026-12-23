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

COMMIT_SHA = 'a123b456c789def0123456789abcdef012345678'
PUBLIC_COMMIT = {
    'repository': {'full_name': 'someone/pfetch', 'private': False},
    'commit': {'message': 'Improve cache freshness\r\n\r\nExplain cache changes',
               'author': {'date': '2025-02-15T13:27:18+01:00'},
               'committer': {'date': '2025-02-16T12:27:18Z'}},
    'sha': COMMIT_SHA,
    'html_url': f'https://github.com/someone/pfetch/commit/{COMMIT_SHA}',
}
COMMIT_SEARCH = json.dumps({'items': [
    PUBLIC_COMMIT,
    dict(PUBLIC_COMMIT, repository={'full_name': 'someone/private', 'private': True}),
    dict(PUBLIC_COMMIT, repository={'full_name': 'someone/internal', 'private': False,
                                    'visibility': 'internal'}),
]})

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
if url.startswith('https://api.github.com/search/commits?'):
    output.write_text(os.environ.get('TEST_COMMITS_BODY', '{"items": []}'))
    print(os.environ.get('TEST_COMMITS_STATUS', '200'), end='')
elif url.startswith('https://api.github.com/users/'):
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
    print(os.environ.get('TEST_LINKEDIN_STATUS', '200'))
    print(os.environ.get('TEST_LINKEDIN_EFFECTIVE_URL', url), end='')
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
                    'TEST_COMMITS_BODY', 'TEST_COMMITS_STATUS',
                    'TEST_CHAFA_FAIL', 'NO_COLOR', 'TMUX', 'STY', 'TERM_PROGRAM',
                    'KITTY_WINDOW_ID', 'ITERM_SESSION_ID', 'TEST_PINNED_HTML',
                    'TEST_PINNED_STATUS', 'TEST_PINNED_FAIL', 'TEST_LINKEDIN_BODY',
                    'TEST_LINKEDIN_STATUS', 'TEST_LINKEDIN_FAIL', 'TEST_LINKEDIN_EFFECTIVE_URL',
                    'TEST_WEBSITE_BODY',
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
        self.assertEqual(json.loads(first.stdout), PROFILE)
        self.assert_success(self.run_cli('git', 'octocat', '--json'))
        profile_url = 'https://api.github.com/users/octocat'
        self.assertEqual([request['url'] for request in self.requests()], [profile_url])
        self.assert_success(self.run_cli('octocat', '--refresh', '--json'))
        self.assertEqual([request['url'] for request in self.requests()], [profile_url, profile_url])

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
                     ['octocat', '--offline', '--refresh'], ['linkedin', 'someone'],
                     ['git'], ['resume'], ['resume', 'cv.pdf', '--expanded'],
                     ['linkedin', '/in/janedoe', '--expanded'],
                     ['linkedin', '/in/'], ['linkedin', '/in/one/two'],
                     ['linkedin', 'https://linkedin.com.example.org/in/janedoe'],
                     ['show'], ['export', 'octocat'], ['octocat', '--html', 'out.html'],
                     ['export', 'octocat', '--html', 'out.html', '--json'],
                     ['linkedin'], ['linkedin', '/in/janedoe', '--offline'],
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
        result = self.run_cli('octocat', '--expanded', '--image', 'ascii', tty=True,
                              GITHUB_TOKEN=token)
        self.assert_success(result)
        requests = self.requests()
        self.assertEqual(len(requests), 4)
        self.assertTrue(requests[0]['authenticated'])
        self.assertFalse(requests[1]['authenticated'])
        self.assertTrue(requests[2]['authenticated'])
        self.assertFalse(requests[3]['authenticated'])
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

    def test_github_expanded_after_basic_fetch_uses_fresh_profile_cache(self):
        body = dict(PROFILE, email='octocat@example.com', twitter_username='octocat')
        basic = self.run_cli('git', 'octocat', TEST_BODY=json.dumps(body))
        self.assert_success(basic)
        self.assertIn('Email:     octocat@example.com', basic.stdout)
        self.assertIn('Twitter:   @octocat', basic.stdout)
        self.assertNotIn('Pinned repos:', basic.stdout)
        self.assertNotIn('Recent commits:', basic.stdout)
        self.assertEqual(len(self.requests()), 1)

        result = self.run_cli('git', 'octocat', '--expanded',
                              TEST_PINNED_HTML=self.fixture('github_pinned.html'),
                              TEST_COMMITS_BODY=COMMIT_SEARCH)
        self.assert_success(result)
        output = result.stdout
        self.assertIn('Pinned repos:', output)
        self.assertIn('  pfetch-demo (Bash, 42 stars)', output)
        self.assertIn('    Profile fetcher demo', output)
        self.assertIn('    https://github.com/octocat/pfetch-demo', output)
        self.assertIn('  second-pin (Python, 1200 stars)', output)
        self.assertIn('Recent commits:', output)
        self.assertIn(f'2025-02-15T13:27:18+01:00  someone/pfetch {COMMIT_SHA[:7]}'
                      '  Improve cache freshness', output)
        self.assertIn(PUBLIC_COMMIT['html_url'], output)
        self.assertNotIn('Explain cache changes', output)
        profile_url, pins_url, commits_url = [request['url'] for request in self.requests()]
        self.assertEqual(profile_url, 'https://api.github.com/users/octocat')
        self.assertEqual(pins_url, 'https://github.com/octocat')
        self.assertRegex(commits_url,
                         r'^https://api\.github\.com/search/commits\?q=author%3Aoctocat\+is%3Apublic'
                         r'\+author-date%3A%3C%3D\d{4}-\d{2}-\d{2}T\d{2}%3A\d{2}%3A\d{2}Z'
                         r'&sort=author-date&order=desc&per_page=5$')

        for flags in ((), ('--offline',)):
            result = self.run_cli('github', 'octocat', '--expanded', '--json', *flags,
                                  TEST_CURL_FAIL='1')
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
            self.assertEqual(data['recent_commits'], [{
                'repository': 'someone/pfetch', 'message': 'Improve cache freshness',
                'sha': COMMIT_SHA, 'author_date': '2025-02-15T13:27:18+01:00',
                'url': PUBLIC_COMMIT['html_url'],
            }])

        result = self.run_cli('github', 'octocat', '--json')
        self.assert_success(result)
        self.assertEqual(json.loads(result.stdout), body)
        result = self.run_cli('show', 'octocat', '--json')
        self.assert_success(result)
        github = json.loads(result.stdout)['github']
        self.assertEqual(github['pinned_repos'][0]['name'], 'pfetch-demo')
        self.assertNotIn('recent_commits', github)
        self.assertEqual(len(self.requests()), 3)

    def test_pinned_fetch_failure_is_nonfatal(self):
        for changes in ({'TEST_PINNED_STATUS': '500'}, {'TEST_PINNED_FAIL': '1'}):
            with self.subTest(changes=changes):
                cache = self.base / f"cache-{'-'.join(changes.values())}"
                result = self.run_cli('git', 'octocat', '--expanded', '--json',
                                      XDG_CACHE_HOME=str(cache), TEST_COMMITS_BODY=COMMIT_SEARCH,
                                      **changes)
                self.assert_success(result)
                self.assertIn('pinned', result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data['login'], 'octocat')
                self.assertEqual(data['pinned_repos'], [])
                self.assertEqual(data['recent_commits'][0]['sha'], COMMIT_SHA)

    def test_github_expanded_commit_failures_retry_without_refetching_pins(self):
        self.assert_success(self.run_cli('git', 'octocat'))
        offline = self.run_cli('git', 'octocat', '--expanded', '--offline', '--json')
        self.assert_success(offline)
        self.assertEqual(json.loads(offline.stdout),
                         dict(PROFILE, pinned_repos=[], recent_commits=[]))
        self.assertEqual(len(self.requests()), 1)

        result = self.run_cli('git', 'octocat', '--expanded', '--json',
                              TEST_PINNED_HTML=self.fixture('github_pinned.html'),
                              TEST_COMMITS_STATUS='403', TEST_COMMITS_BODY=COMMIT_SEARCH)
        self.assert_success(result)
        self.assertIn('HTTP 403', result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['pinned_repos'][0]['name'], 'pfetch-demo')
        self.assertEqual(data['recent_commits'], [])
        self.assertEqual(len(self.requests()), 3)

        result = self.run_cli('git', 'octocat', '--expanded', '--json',
                              TEST_COMMITS_BODY=COMMIT_SEARCH)
        self.assert_success(result)
        self.assertEqual(json.loads(result.stdout)['recent_commits'][0]['sha'], COMMIT_SHA)
        self.assertTrue(self.requests()[3]['url'].startswith('https://api.github.com/search/commits?'))
        self.assertEqual(len(self.requests()), 4)

        result = self.run_cli('git', 'octocat', '--expanded', '--refresh', '--json',
                              TEST_PINNED_STATUS='500', TEST_COMMITS_BODY='{"message": "error"}')
        self.assert_success(result)
        self.assertIn('pinned repositories', result.stderr)
        self.assertIn('invalid recent commit search result', result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['pinned_repos'][0]['name'], 'pfetch-demo')
        self.assertEqual(data['recent_commits'][0]['sha'], COMMIT_SHA)
        urls = [request['url'] for request in self.requests()]
        self.assertEqual(urls[4:], urls[:3])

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

        result = self.run_cli('linkedin', '/in/janedoe/?trk=example', '--json',
                              TEST_LINKEDIN_BODY=body,
                              TEST_LINKEDIN_EFFECTIVE_URL='https://de.linkedin.com/in/JaneDoe/?trk=guest')
        self.assert_success(result)
        self.assertEqual(self.requests()[-1]['url'], 'https://www.linkedin.com/in/janedoe')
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
            ({'TEST_LINKEDIN_EFFECTIVE_URL': 'https://www.linkedin.com/authwall?trk=guest'}, 'login wall'),
            ({'TEST_LINKEDIN_BODY': '<h1>Sign in to LinkedIn</h1><a href="https://example.com">Help</a>'},
             'no usable public profile data'),
        ]
        for changes, message in cases:
            with self.subTest(changes=changes):
                result = self.run_cli('linkedin', url, **changes)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertIn('pfetch:', result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_linkedin_rejects_mismatched_identity(self):
        body = self.fixture('linkedin.html')
        cases = [
            (body, 'https://www.linkedin.com/in/another', 'different public profile'),
            (body, 'https://example.com/in/janedoe', 'outside the requested public profile'),
            (body.replace('/in/janedoe/', '/in/another/'),
             'https://www.linkedin.com/in/janedoe', 'canonical URL does not match'),
        ]
        for page, effective_url, message in cases:
            with self.subTest(message=message):
                result = self.run_cli('linkedin', '/in/janedoe', '--json',
                                      TEST_LINKEDIN_BODY=page,
                                      TEST_LINKEDIN_EFFECTIVE_URL=effective_url)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')
                self.assertIn(message, result.stderr)

        result = self.run_cli('show', 'octocat', '--linkedin', '/in/janedoe', '--json',
                              TEST_LINKEDIN_BODY=body,
                              TEST_LINKEDIN_EFFECTIVE_URL='https://www.linkedin.com/in/another')
        self.assert_success(result)
        self.assertEqual(set(json.loads(result.stdout)), {'github'})
        self.assertIn('continuing without LinkedIn data', result.stderr)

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
                              '--linkedin', 'in/janedoe',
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

    def test_show_offline_skips_linkedin(self):
        self.assert_success(self.run_cli('show', 'octocat'))
        before = len(self.requests())
        result = self.run_cli('show', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe', '--offline')
        self.assert_success(result)
        self.assertIn('skipping LinkedIn lookup', result.stderr)
        self.assertEqual(len(self.requests()), before)

    def test_show_continues_when_optional_sources_fail(self):
        result = self.run_cli('show', 'octocat',
                              '--linkedin', 'https://www.linkedin.com/in/janedoe',
                              '--website', 'https://example.dev',
                              TEST_LINKEDIN_STATUS='999', TEST_WEBSITE_STATUS='500')
        self.assert_success(result)
        self.assertIn('The Octocat', result.stdout)
        self.assertNotIn('Jane Doe', result.stdout)
        self.assertIn('continuing without LinkedIn data', result.stderr)
        self.assertIn('continuing without website data', result.stderr)

        result = self.run_cli('show', 'octocat', '--linkedin', '/in/janedoe',
                              '--website', 'https://example.dev', TEST_WEBSITE_STATUS='500',
                              TEST_LINKEDIN_BODY=self.fixture('linkedin.html'))
        self.assert_success(result)
        self.assertIn('Jane Doe', result.stdout)
        self.assertIn('continuing without website data', result.stderr)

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
        body = ('<h1 class="top-card-layout__title">Evil &lt;b&gt;</h1>'
                '<h2 class="top-card-layout__headline">'
                'Hi \x1b[31m &lt;script&gt;alert(1)&lt;/script&gt;</h2>')
        result = self.run_cli('show', 'octocat', '--linkedin', '/in/evil', '--json',
                              TEST_LINKEDIN_BODY=body)
        self.assert_success(result)
        document = json.loads(result.stdout)
        self.assertNotIn('\x1b', document['linkedin']['headline'])

        output = self.base / 'evil.html'
        result = self.run_cli('export', 'octocat', '--linkedin', '/in/evil',
                              '--html', str(output), TEST_LINKEDIN_BODY=body)
        self.assert_success(result)
        html_text = output.read_text()
        self.assertNotIn('<script', html_text.lower())
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html_text)
        self.assertIn('Evil &lt;b&gt;', html_text)
        self.assert_self_contained_html(html_text)

    def write_resume_pdf(self, path, stream):
        objects = [
            b'<< /Type /Catalog /Pages 2 0 R >>',
            b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
            b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica '
            b'/Encoding /WinAnsiEncoding >>',
            f'<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'\nendstream',
        ]
        pdf = bytearray(b'%PDF-1.4\n')
        offsets = [0]
        for number, obj in enumerate(objects, 1):
            offsets.append(len(pdf))
            pdf.extend(f'{number} 0 obj\n'.encode() + obj + b'\nendobj\n')
        xref = len(pdf)
        pdf.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
        for offset in offsets[1:]:
            pdf.extend(f'{offset:010} 00000 n \n'.encode())
        pdf.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n'
                   f'startxref\n{xref}\n%%EOF\n'.encode())
        path.write_bytes(pdf)

    @unittest.skipUnless(shutil.which('pdftotext'), 'Poppler pdftotext unavailable')
    def test_resume_pdf_profile_and_terminal_are_local(self):
        path = self.base / '-resume; Ada Lovelace.pdf'
        lines = [
            'Ada Lovelace',
            'Research Engineer',
            'ada@example.net | +44 20 7946 0958 | linkedin.com/in/ada',
            'Location: London, UK | https://ada.example',
            '',
            'Professional Summary',
            'Designs analytical computation systems.',
            '',
            'Work Experience',
            'Senior Researcher',
            'Analytical Engines',
            'Jan 2021 - Present',
            'Led review of numerical methods.',
            '',
            'Research Assistant at Mathematics Lab (2018 - 2020)',
            '- Documented computation workflows.',
            '',
            'Education',
            'M.Sc. Mathematics | Example University',
            '2016 - 2018',
            '',
            'Technical Skills: Python; Numerical Analysis | Typesetting',
            '- Technical Writing',
            'Publications',
            'A report on computation',
        ]
        stream = bytearray(b'BT /F1 11 Tf 13 TL 54 742 Td\n')
        for line in lines:
            escaped = line.replace('\\', '\\\\').replace('(', r'\(').replace(')', r'\)')
            stream.extend(f'({escaped}) Tj T*\n'.encode())
        stream.extend(b'ET')
        self.write_resume_pdf(path, stream)

        result = self.run_cli('resume', str(path), '--json')
        self.assert_success(result)
        profile = json.loads(result.stdout)
        self.assertEqual(profile['name'], 'Ada Lovelace')
        self.assertEqual(profile['headline'], 'Research Engineer')
        self.assertEqual(profile['location'], 'London, UK')
        self.assertEqual(profile['email'], 'ada@example.net')
        self.assertEqual(profile['phone'], '+44 20 7946 0958')
        self.assertEqual(profile['website'], 'https://ada.example')
        self.assertEqual(profile['links'], ['https://linkedin.com/in/ada'])
        self.assertEqual(profile['about'], 'Designs analytical computation systems.')
        self.assertEqual(profile['experiences'], [
            {'title': 'Senior Researcher', 'organization': 'Analytical Engines',
             'dates': 'Jan 2021 - Present', 'description': 'Led review of numerical methods.'},
            {'title': 'Research Assistant', 'organization': 'Mathematics Lab',
             'dates': '2018 - 2020', 'description': 'Documented computation workflows.'},
        ])
        self.assertEqual(profile['education'], [
            {'school': 'Example University', 'degree': 'M.Sc. Mathematics', 'dates': '2016 - 2018'},
        ])
        self.assertEqual(profile['skills'],
                         ['Python', 'Numerical Analysis', 'Typesetting', 'Technical Writing'])

        result = self.run_cli('resume', str(path))
        self.assert_success(result)
        for expected in ('Ada Lovelace', 'Senior Researcher at Analytical Engines (Jan 2021 - Present)',
                         'Led review of numerical methods.', 'M.Sc. Mathematics, Example University',
                         'Skills:', 'Technical Writing'):
            self.assertIn(expected, result.stdout)
        self.assertEqual(self.requests(), [])

    def test_resume_rejects_non_pdf_and_non_local_inputs(self):
        path = self.base / 'fake.pdf'
        path.write_text('plain text, not a PDF')
        result = self.run_cli('resume', str(path), '--json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not a valid PDF', result.stderr)
        self.assertEqual(result.stdout, '')

        fifo = self.base / 'pipe.pdf'
        os.mkfifo(fifo)
        result = self.run_cli('resume', str(fifo), '--json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('must be a regular file', result.stderr)
        self.assertEqual(result.stdout, '')

        for path in (self.base / 'missing.pdf', 'https://example.org/resume.pdf'):
            with self.subTest(path=path):
                result = self.run_cli('resume', str(path), '--json')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('PDF', result.stderr)
                self.assertEqual(result.stdout, '')
        self.assertEqual(self.requests(), [])

    @unittest.skipUnless(shutil.which('pdftotext'), 'Poppler pdftotext unavailable')
    def test_resume_reports_malformed_and_image_only_pdfs(self):
        malformed = self.base / 'malformed.pdf'
        malformed.write_bytes(b'%PDF-1.4\nincomplete')
        result = self.run_cli('resume', str(malformed), '--json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('could not extract text', result.stderr)
        self.assertEqual(result.stdout, '')

        scan = self.base / 'scan.pdf'
        self.write_resume_pdf(scan, b'q 100 0 0 100 54 600 cm\n'
                                    b'BI /W 1 /H 1 /CS /G /BPC 8 /F /AHx ID\n00>\nEI\nQ')
        result = self.run_cli('resume', str(scan), '--json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('OCR', result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertEqual(self.requests(), [])


if __name__ == '__main__':
    unittest.main()
