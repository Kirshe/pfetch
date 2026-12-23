#!/usr/bin/env python3
"""Parsing and rendering helpers for pfetch. Uses the Python standard library."""
import html
import json
import os
import re
import stat
import subprocess
import sys
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote_to_bytes, urljoin, urlparse

PROG = 'pfetch'

VOID_TAGS = {
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
    'link', 'meta', 'param', 'source', 'track', 'wbr',
}

SOCIAL_HOSTS = (
    'github.com', 'gitlab.com', 'linkedin.com', 'twitter.com', 'x.com',
    'mastodon.social', 'bsky.app', 'facebook.com', 'instagram.com',
    'youtube.com', 'medium.com', 'stackoverflow.com', 'dev.to', 'substack.com',
)

_CTRL = re.compile(r'[\x00-\x1f\x7f-\x9f]')
_BIDI = re.compile(r'[\u202a-\u202e\u2066-\u2069]')

CSS = """
:root {
  color-scheme: light dark;
  --bg: #ffffff;
  --fg: #1b1f23;
  --muted: #57606a;
  --border: #d0d7de;
  --accent: #0969da;
  --card: #f6f8fa;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --fg: #e6edf3;
    --muted: #8d96a0;
    --border: #30363d;
    --accent: #58a6ff;
    --card: #161b22;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--fg);
  font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
}
main { max-width: 840px; margin: 0 auto; padding: 2.5rem 1.25rem 4rem; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.hero { padding-bottom: 1.5rem; border-bottom: 1px solid var(--border); margin-bottom: 2rem; }
.hero h1 { margin: 0 0 .25rem; font-size: 2rem; line-height: 1.2; }
.headline { margin: 0 0 .25rem; font-size: 1.15rem; }
.location, .meta { color: var(--muted); margin: .25rem 0; }
.links { margin-top: .75rem; display: flex; flex-wrap: wrap; gap: .5rem; }
.pill {
  display: inline-block;
  padding: .2rem .7rem;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: .9rem;
}
section { margin: 0 0 2rem; }
h2 { font-size: 1.3rem; margin: 0 0 .75rem; padding-bottom: .3rem; border-bottom: 1px solid var(--border); }
h3 { font-size: 1.05rem; margin: 1.25rem 0 .5rem; }
h4 { margin: 0 0 .35rem; font-size: 1rem; }
p { margin: .4rem 0; }
ul { margin: .4rem 0; padding-left: 1.25rem; }
.facts { list-style: none; padding-left: 0; }
.facts li { margin: .2rem 0; }
.label { display: inline-block; min-width: 6.5rem; color: var(--muted); }
.stats { list-style: none; padding-left: 0; display: flex; flex-wrap: wrap; gap: 1.25rem; margin: .75rem 0; }
.stats li { color: var(--muted); }
.stats strong { color: var(--fg); font-size: 1.1rem; margin-right: .25rem; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: .75rem; }
.card { border: 1px solid var(--border); border-radius: 8px; padding: .85rem; background: var(--card); }
.timeline { list-style: none; padding-left: 0; }
.timeline li { border-left: 2px solid var(--border); padding: 0 0 .9rem .9rem; margin-left: .25rem; }
.role { margin: 0; font-weight: 600; }
.links-list { padding-left: 1.25rem; }
footer { margin-top: 2.5rem; padding-top: 1rem; border-top: 1px solid var(--border); font-size: .85rem; }
@media print {
  body { background: #fff; color: #000; }
  main { max-width: none; padding: 0; }
  a { color: #000; }
  .pill { border-color: #999; }
}
""".strip()


def die(message):
    sys.stderr.write(f'{PROG}: {message}\n')
    sys.exit(1)


def clean(value, limit=300, collapse=False):
    """Match the shell version: strip controls, bidi overrides, and cap length."""
    if value is None:
        return ''
    text = _CTRL.sub(' ', str(value))
    text = _BIDI.sub('', text)
    if collapse:
        text = re.sub(r'\s+', ' ', text).strip()
    return text[:limit]


def add_unique(seq, value):
    if value and value not in seq:
        seq.append(value)


def read_file(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            return handle.read()
    except OSError as exc:
        die(f'cannot read {path}: {exc.strerror}')


def read_json(path, what):
    text = read_file(path)
    try:
        return json.loads(text)
    except ValueError:
        die(f'{what} is not valid JSON: {path}')


def emit_json(value):
    json.dump(value, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write('\n')


def is_social_host(host):
    host = (host or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    return any(host == known or host.endswith('.' + known) for known in SOCIAL_HOSTS)


def is_linkedin_url(url):
    host = (urlparse(url).hostname or '').lower()
    return host == 'linkedin.com' or host.endswith('.linkedin.com')


# ---------------------------------------------------------------- URLs

def linkedin_profile_slug(url, base=''):
    try:
        parsed = urlparse(urljoin(base, url))
        host = parsed.hostname or ''
    except ValueError:
        return None
    if parsed.scheme not in ('http', 'https') or not re.fullmatch(r'([a-z]{2,3}\.)?linkedin\.com', host):
        return None
    match = re.fullmatch(r'/in/([A-Za-z0-9][A-Za-z0-9_%\-]{0,199})/*', parsed.path)
    return match[1] if match else None


def cmd_linkedin_url(args):
    if len(args) != 1:
        die('linkedin-url requires one argument')
    expected = 'expected a LinkedIn public profile URL or /in/name path'
    raw = args[0].strip()
    if not raw or any(char.isspace() for char in raw):
        die(expected)
    if raw.startswith(('in/', '/in/')):
        raw = 'https://www.linkedin.com/' + raw.lstrip('/')
    elif '://' not in raw:
        raw = 'https://' + raw
    slug = linkedin_profile_slug(raw)
    if slug is None:
        die(expected)
    sys.stdout.write(f'https://www.linkedin.com/in/{slug}\n')


def cmd_website_url(args):
    if len(args) != 1:
        die('website-url requires one argument')
    raw = args[0].strip()
    if not raw or any(char.isspace() for char in raw):
        die('expected an http(s) website URL')
    if '://' not in raw:
        raw = 'https://' + raw
    try:
        parsed = urlparse(raw)
        host = parsed.hostname or ''
    except ValueError:
        die('expected an http(s) website URL')
    if parsed.scheme not in ('http', 'https') or not host:
        die('expected an http(s) website URL')
    if '.' not in host and host != 'localhost':
        die('expected an http(s) website URL')
    sys.stdout.write(parsed.geturl() + '\n')


# ---------------------------------------------------------------- GitHub pinned repos

class PinnedParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.level = 0
        self.current = None
        self.item_level = None
        self.capture = None
        self.buf = []
        self.items = []
        self.pending_meta = None

    def handle_starttag(self, tag, attrs):
        if tag in VOID_TAGS:
            return
        self.level += 1
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if self.current is None:
            if 'pinned-item-list-item' in classes:
                self.current = {
                    'name': None, 'description': None,
                    'language': None, 'stars': None, 'url': None,
                }
                self.item_level = self.level
                self.capture = None
                self.buf = []
            return
        if self.capture is not None:
            return
        href = (attributes.get('href') or '').strip()
        match = re.fullmatch(r'/([^/?#]+)/([^/?#]+)/?', href)
        if tag == 'a' and match and self.current.get('name') is None:
            self.current['name'] = match.group(2)
            self.current['url'] = f'https://github.com/{match.group(1)}/{match.group(2)}'
            self._start('name', self.level)
        elif tag == 'p' and any('pinned-item-desc' in cls for cls in classes):
            self._start('description', self.level)
        elif attributes.get('itemprop') == 'programmingLanguage':
            self._start('language', self.level)
        elif attributes.get('id') == 'repo-stars-counter-star':
            stars = parse_count(attributes.get('title'))
            if stars is not None:
                self.current['stars'] = stars
            self._start('stars', self.level)
        elif tag == 'svg' and self.pending_meta is not None and self.level > self.pending_meta \
                and (attributes.get('aria-label') or '').lower() == 'stars':
            # Current GitHub markup: <span class="pinned-item-meta"><svg aria-label="stars">... 14.4k</span>
            self.capture = ('stars', self.pending_meta)
            self.buf = []
        elif tag == 'span' and 'pinned-item-meta' in classes and self.current.get('stars') is None:
            self.pending_meta = self.level

    def _start(self, field, level):
        self.capture = (field, level)
        self.buf = []

    def handle_data(self, data):
        if self.capture is not None:
            self.buf.append(data)

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        if self.capture is not None and self.level == self.capture[1]:
            field = self.capture[0]
            text = clean(''.join(self.buf), 300, collapse=True)
            if text:
                if field == 'description':
                    self.current['description'] = text
                elif field == 'language':
                    self.current['language'] = text
                elif field == 'stars' and self.current.get('stars') is None:
                    stars = parse_count(text)
                    if stars is not None:
                        self.current['stars'] = stars
                elif field == 'name' and self.current.get('name'):  # keep link text when present
                    self.current['name'] = text
            self.capture = None
            self.buf = []
        if self.pending_meta is not None and self.level == self.pending_meta:
            self.pending_meta = None
        if self.current is not None and self.level == self.item_level:
            if self.current.get('name'):
                self.items.append(self.current)
            self.current = None
        self.level -= 1


def parse_count(text):
    if not text:
        return None
    value = re.sub(r'[\s,]', '', str(text)).lower()
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([km])?', value)
    if not match:
        return None
    number = float(match.group(1))
    if match.group(2) == 'k':
        number *= 1000
    elif match.group(2) == 'm':
        number *= 1000000
    return int(number)


def parse_pinned(raw):
    parser = PinnedParser()
    parser.feed(raw)
    parser.close()
    return parser.items[:6]


def cmd_github_doc(args):
    if len(args) != 3:
        die('github-doc requires profile, pinned HTML, and recent commit paths')
    profile_path, pinned_path, commits_path = args
    profile = read_json(profile_path, 'GitHub profile')
    if not isinstance(profile, dict) or not isinstance(profile.get('login'), str):
        die('GitHub profile JSON must be an object with a login')
    profile.pop('pinned_repos', None)
    profile.pop('recent_commits', None)
    if pinned_path:
        try:
            with open(pinned_path, 'r', encoding='utf-8', errors='replace') as handle:
                profile['pinned_repos'] = parse_pinned(handle.read())
        except OSError:
            profile['pinned_repos'] = []
    if commits_path:
        try:
            with open(commits_path, 'r', encoding='utf-8') as handle:
                commits = json.load(handle)
        except (OSError, ValueError):
            commits = []
        profile['recent_commits'] = commits if isinstance(commits, list) else []
    emit_json(profile)


# ---------------------------------------------------------------- LinkedIn

class LinkedInParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.level = 0
        self.sections = []
        self.items = []
        self.name = ''
        self.headline = ''
        self.location = ''
        self.about = ''
        self.experiences = []
        self.education = []
        self.emails = []
        self.phones = []
        self.links = []
        self.capture = None
        self.script = None
        self.jsonld_texts = []
        self.canonical_url = ''

    def _section_key(self):
        return ' '.join(key for _, key in self.sections).lower()

    def _in_section(self, *words):
        key = self._section_key()
        return any(word in key for word in words)

    def handle_starttag(self, tag, attrs):
        if tag in VOID_TAGS:
            if tag == 'link' and not self.canonical_url:
                attributes = dict(attrs)
                if 'canonical' in (attributes.get('rel') or '').lower().split():
                    self.canonical_url = (attributes.get('href') or '').strip()
            return
        self.level += 1
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        cls = ' '.join(classes).lower()
        ident = (attributes.get('id') or '').lower()
        if tag == 'section':
            self.sections.append((self.level, ident + ' ' + cls))
        if tag == 'script':
            if (attributes.get('type') or '').strip().lower() == 'application/ld+json':
                self.script = (self.level, [])
            return
        if tag == 'li' and not self.items:
            kind = None
            if self._in_section('experience'):
                kind = 'experience'
            elif self._in_section('education'):
                kind = 'education'
            if kind:
                self.items.append((self.level, kind, {}))
                return
        if self.capture is not None:
            return
        if tag == 'a':
            self._record_anchor((attributes.get('href') or '').strip())
        if self.items:
            _, kind, item = self.items[-1]
            self._start_item_capture(tag, cls, item, kind)
        elif tag == 'h1' and not self.name and ('top-card' in cls or self._in_section('top-card')):
            self._start('name', 300)
        elif 'headline' in cls and not self.headline:
            self._start('headline', 300)
        elif ('first-subline' in cls or 'top-card__location' in cls) and not self.location:
            self._start('location', 300)
        elif self._in_section('about', 'summary') and not self.about:
            if 'core-section-container__content' in cls or 'description' in cls or tag == 'p':
                self._start('about', 4000)

    def _start(self, field, limit, target=None):
        self.capture = {
            'field': field, 'level': self.level, 'limit': limit,
            'target': target, 'buf': [],
        }

    def _start_item_capture(self, tag, cls, item, kind):
        if kind == 'experience':
            if ('experience-item__title' in cls or (tag == 'h3' and not item.get('title'))) \
                    and not item.get('title'):
                self._start('title', 300, item)
            elif ('experience-item__subtitle' in cls or 'organization' in cls or 'company' in cls) \
                    and not item.get('organization'):
                self._start('organization', 300, item)
            elif ('duration' in cls or 'date-range' in cls or 'meta-item' in cls) \
                    and not item.get('dates'):
                self._start('dates', 300, item)
            elif 'description' in cls and not item.get('description'):
                self._start('description', 2000, item)
            elif tag == 'p' and not item.get('organization'):
                self._start('organization', 300, item)
        else:
            if ('school' in cls or 'institution' in cls or tag == 'h3') and not item.get('school'):
                self._start('school', 300, item)
            elif ('degree' in cls or tag == 'h4') and not item.get('degree'):
                self._start('degree', 300, item)
            elif ('duration' in cls or 'date' in cls) and not item.get('dates'):
                self._start('dates', 300, item)

    def _record_anchor(self, href):
        if not href:
            return
        low = href.lower()
        if low.startswith('mailto:'):
            address = href[7:].split('?')[0].strip()
            if '@' in address:
                add_unique(self.emails, clean(address, 254, collapse=True))
            return
        if low.startswith('tel:'):
            number = href[4:].split('?')[0].strip()
            if number:
                add_unique(self.phones, clean(number, 60, collapse=True))
            return
        if low.startswith(('javascript:', 'data:', '#')):
            return
        if href.startswith(('//',)):
            href = 'https:' + href
        if not href.startswith(('http://', 'https://')):
            return
        parsed_href = urlparse(href)
        host = (parsed_href.hostname or '').lower()
        if host == 'linkedin.com' or host.endswith('.linkedin.com'):
            # LinkedIn wraps outbound links in /redir/redirect?url=...; other
            # linkedin.com links are site navigation, recommendations or CTAs.
            if parsed_href.path.rstrip('/') == '/redir/redirect':
                target = (parse_qs(parsed_href.query).get('url') or [''])[0]
                if target.startswith(('http://', 'https://')):
                    add_unique(self.links, clean(target, 500, collapse=True))
            return
        if self._in_section('contact') or is_social_host(host):
            add_unique(self.links, clean(href, 500, collapse=True))

    def handle_data(self, data):
        if self.script is not None:
            self.script[1].append(data)
        elif self.capture is not None:
            self.capture['buf'].append(data)

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        if self.script is not None and self.level == self.script[0]:
            self.jsonld_texts.append(''.join(self.script[1]))
            self.script = None
        elif self.capture is not None and self.level == self.capture['level']:
            cap = self.capture
            self.capture = None
            text = clean(''.join(cap['buf']), cap['limit'], collapse=True)
            if text:
                if cap['target'] is None:
                    setattr(self, cap['field'], text)
                elif not cap['target'].get(cap['field']):
                    cap['target'][cap['field']] = text
        if self.items and self.level == self.items[-1][0]:
            _, kind, item = self.items.pop()
            if kind == 'experience':
                entry = normalize_experience(item)
                if any(entry.get(key) for key in ('title', 'organization', 'dates', 'description')):
                    self.experiences.append(entry)
            else:
                entry = normalize_education(item)
                if any(entry.get(key) for key in ('school', 'degree', 'dates')):
                    self.education.append(entry)
        if self.sections and self.level == self.sections[-1][0]:
            self.sections.pop()
        self.level -= 1


def extract_persons(texts):
    persons = []

    def visit(node):
        if isinstance(node, dict):
            types = node.get('@type')
            if isinstance(types, str):
                types = [types]
            if isinstance(types, list) and any(
                    isinstance(kind, str) and kind.lower() == 'person' for kind in types):
                persons.append(node)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    for text in texts:
        try:
            visit(json.loads(text))
        except (ValueError, TypeError):
            continue
    return persons


def names_from(value):
    if isinstance(value, dict):
        return names_from(value.get('name') or value.get('legalName'))
    if isinstance(value, list):
        result = []
        for item in value:
            result.extend(names_from(item))
        return result
    if isinstance(value, (str, int, float)):
        cleaned = clean(value, 300, collapse=True)
        return [cleaned] if cleaned else []
    return []


def urls_from(value):
    if isinstance(value, str):
        cleaned = clean(value, 500, collapse=True)
        return [cleaned] if cleaned else []
    if isinstance(value, list):
        result = []
        for item in value:
            result.extend(urls_from(item))
        return result
    return []


def merge_persons(persons):
    merged = {
        'name': None, 'headline': None, 'description': None,
        'location': None, 'organizations': [], 'schools': [],
        'links': [], 'emails': [], 'phones': [], 'website': None,
    }
    for person in persons:
        address = person.get('address')
        location = None
        if isinstance(address, dict):
            parts = [clean(address.get(key), 120, collapse=True)
                     for key in ('streetAddress', 'addressLocality', 'addressRegion', 'addressCountry')]
            parts = [part for part in parts if part]
            location = ', '.join(parts) or None
        elif isinstance(address, str):
            location = clean(address, 300, collapse=True) or None
        email = person.get('email')
        email_list = []
        for item in urls_from(email) if isinstance(email, list) else ([clean(email, 254, collapse=True)] if email else []):
            item = item[7:] if item.lower().startswith('mailto:') else item
            if '@' in item:
                add_unique(email_list, clean(item, 254, collapse=True))
        phone = person.get('telephone')
        phone_list = urls_from(phone)
        url = person.get('url')
        if isinstance(url, dict):
            url = url.get('@id') or url.get('url')
        url = clean(url, 500, collapse=True) if isinstance(url, str) else None
        fields = {
            'name': (names_from(person.get('name')) or [None])[0],
            'headline': (names_from(person.get('headline') or person.get('jobTitle')) or [None])[0],
            'description': text_value(person.get('description'), 4000),
            'location': location,
            'website': url if url and not is_linkedin_url(url) else None,
        }
        for key, value in fields.items():
            if not merged[key] and value:
                merged[key] = value
        groups = {
            'organizations': names_from(person.get('worksFor') or person.get('worksfor')),
            'schools': names_from(person.get('alumniOf') or person.get('alumni_of')),
            'links': urls_from(person.get('sameAs') or person.get('same_as')),
            'emails': email_list,
            'phones': phone_list,
        }
        for key, values in groups.items():
            for value in values:
                add_unique(merged[key], value)
    return merged


def first_key(mapping, *keys):
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        value = mapping.get(key)
        if value not in (None, ''):
            return value
    return None


def text_value(value, limit=300):
    if isinstance(value, dict):
        value = first_key(value, 'name', 'title', 'value')
    if isinstance(value, list):
        parts = [text_value(item, limit) for item in value]
        parts = [part for part in parts if part]
        return ', '.join(parts) if parts else None
    if value is None:
        return None
    cleaned = clean(value, limit, collapse=True)
    if cleaned.lower() in ('-', '--', '—', '–', 'n/a', 'none', 'null'):
        return None
    return cleaned or None


def range_dates(mapping):
    dates = first_key(mapping, 'dates', 'duration', 'date_range', 'period')
    if dates not in (None, ''):
        return dates
    start = first_key(mapping, 'start', 'start_date', 'from')
    end = first_key(mapping, 'end', 'end_date', 'to')
    if start or end:
        start_text = text_value(start)
        end_text = text_value(end) or ('Present' if start_text else None)
        return ' - '.join(part for part in (start_text, end_text) if part)
    return None


def normalize_experience(entry):
    if not isinstance(entry, dict):
        return {
            'title': text_value(entry), 'organization': None,
            'dates': None, 'description': None,
        }
    return {
        'title': text_value(first_key(entry, 'title', 'position', 'role', 'job_title')),
        'organization': text_value(first_key(entry, 'organization', 'org', 'company', 'employer')),
        'dates': text_value(range_dates(entry)),
        'description': text_value(first_key(entry, 'description', 'summary'), 2000),
    }


def normalize_education(entry):
    if not isinstance(entry, dict):
        return {'school': text_value(entry), 'degree': None, 'dates': None}
    return {
        'school': text_value(first_key(entry, 'school', 'institution', 'name', 'organization')),
        'degree': text_value(first_key(entry, 'degree', 'field', 'studyType', 'study_type', 'title')),
        'dates': text_value(range_dates(entry)),
    }


def parse_linkedin_html(raw, profile_url, effective_url):
    expected = unquote_to_bytes(linkedin_profile_slug(profile_url)).lower()

    def matches(slug):
        return slug is not None and unquote_to_bytes(slug).lower() == expected

    effective_slug = linkedin_profile_slug(effective_url)
    if effective_slug is None:
        path = urlparse(effective_url).path.rstrip('/')
        if is_linkedin_url(effective_url) and (
            path in ('/authwall', '/login', '/uas/login') or path.startswith('/checkpoint/')
        ):
            die('LinkedIn redirected to a login wall instead of a public profile')
        die('LinkedIn redirected outside the requested public profile')
    if not matches(effective_slug):
        die('LinkedIn redirected to a different public profile')

    parser = LinkedInParser()
    parser.feed(raw)
    parser.close()
    if parser.canonical_url and not matches(linkedin_profile_slug(parser.canonical_url, effective_url)):
        die('LinkedIn page canonical URL does not match the requested public profile')
    ld = merge_persons(extract_persons(parser.jsonld_texts))
    name = parser.name or ld['name']
    if not name:
        die('LinkedIn returned no usable public profile data')
    experiences = parser.experiences
    if not experiences:
        experiences = [normalize_experience({'organization': org}) for org in ld['organizations']]
        experiences = [item for item in experiences if item.get('organization')]
    education = parser.education
    if not education:
        education = [normalize_education({'school': school}) for school in ld['schools']]
        education = [item for item in education if item.get('school')]
    emails = list(parser.emails)
    for value in ld['emails']:
        add_unique(emails, value)
    phones = list(parser.phones)
    for value in ld['phones']:
        add_unique(phones, value)
    links = list(parser.links)
    for value in ld['links']:
        add_unique(links, value)
    links = [link for link in links if link.rstrip('/') != profile_url]
    website = ld['website']
    if not website:
        for link in links:
            if link.startswith(('http://', 'https://')) and not is_social_host(urlparse(link).hostname or ''):
                website = link
                break
    if website:
        links = [link for link in links if link != website]
    location = parser.location or ''
    if location and (len(location) > 120 or any(marker in location.lower()
                                                for marker in ('contact info', 'sign in', 'join now'))):
        location = ''
    location = location or ld['location'] or None
    return {
        'url': profile_url,
        'name': name,
        'headline': parser.headline or ld['headline'] or None,
        'location': location,
        'about': parser.about or ld['description'] or None,
        'experiences': experiences,
        'education': education,
        'email': emails[0] if emails else None,
        'phone': phones[0] if phones else None,
        'website': website,
        'links': links[:30],
    }


def cmd_linkedin_html(args):
    if len(args) != 3:
        die('linkedin-html requires html-file profile-url effective-url')
    path, profile_url, effective_url = args
    emit_json(parse_linkedin_html(read_file(path), profile_url, effective_url))


# ---------------------------------------------------------------- Résumé

_RESUME_HEADINGS = {
    heading: section for section, headings in (
        ('contact', ('contact', 'contact information', 'contact details')),
        ('about', ('about', 'about me', 'summary', 'professional summary',
                   'career summary', 'profile', 'professional profile', 'objective')),
        ('experiences', ('experience', 'work experience', 'professional experience',
                         'relevant experience', 'employment', 'employment history', 'work history')),
        ('education', ('education', 'academic background', 'academic qualifications')),
        ('skills', ('skills', 'technical skills', 'core skills', 'core competencies',
                    'key skills', 'technical proficiencies', 'technologies')),
        ('other', ('projects', 'certifications', 'awards', 'publications',
                   'volunteering', 'languages', 'interests', 'references')),
    ) for heading in headings
}
_RESUME_CONTACT = re.compile(
    r'https?://[^\s|•<>]+|(?<![@\w.])(?:www\.|(?:linkedin|github)\.com/)[^\s|•<>]+'
    r'|[\w.%+-]+@(?:[\w-]+\.)+[a-z]{2,}'
    r'|(?<!\w)\+?\(?\d[\d(). -]{5,}\d(?!\w)', re.I)
_RESUME_BULLET = re.compile(r'^(?:[•●▪◦‣*–—-]|\d+[.)])\s+')
_RESUME_SEPARATOR = re.compile(r'\s+(?:[|–—@]|at)\s+|\s{2,}', re.I)
_RESUME_MONTH = (r'Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?'
                 r'|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?')
_RESUME_DATE = rf'(?:(?:(?:{_RESUME_MONTH})\.?\s+|\d{{1,2}}/)?(?:19|20)\d{{2}})'
_RESUME_DATES = re.compile(
    rf'(?<!\w){_RESUME_DATE}(?:\s*(?:[-–—]|\bto\b)\s*'
    rf'(?:{_RESUME_DATE}|present|current|now))?$', re.I)
_RESUME_SCHOOL = re.compile(r'\b(?:university|college|school|institute|academy)\b', re.I)
_RESUME_DEGREE = re.compile(
    r'^(?:bachelor|master|doctor|associate|diploma|ph\.?d|[bm]\.?(?:sc|s|a|eng))\b', re.I)


def resume_dates(line):
    candidate = line[:-1] if line.endswith(')') else line
    match = _RESUME_DATES.search(candidate)
    if not match:
        return line, None
    prefix = candidate[:match.start()]
    dates = match.group()
    if candidate != line and not prefix.endswith('('):
        return line, None
    if prefix and not (prefix.endswith(('  ', ' | ', ', ', ' - ', ' – ', ' — ', '('))
                       or re.search(r'[-–—]|\bto\b', dates, re.I)):
        return line, None
    return prefix.rstrip(' |,(-–—'), dates


def resume_entries(lines, education=False):
    groups = []
    group = []
    dated = gap = False
    for line in lines:
        if not line:
            gap = True
            continue
        bullet = _RESUME_BULLET.match(line)
        header, dates = resume_dates(line) if not bullet else (line, None)
        continuation = bullet or (dates and not header and not dated)
        if group and ((gap and not continuation) or (dates and header and dated)):
            groups.append(group)
            group = []
            dated = False
        group.append(line)
        dated = dated or bool(dates)
        gap = False
    if group:
        groups.append(group)

    entries = []
    for group in groups:
        headings = []
        details = []
        dates = None
        after_dates = False
        for line in group:
            if _RESUME_BULLET.match(line):
                details.append(_RESUME_BULLET.sub('', line))
                continue
            header, line_dates = resume_dates(line)
            if line_dates and not dates:
                dates = line_dates
                line = header
                after_dates = bool(headings and not line)
            if not line:
                continue
            if details or len(headings) >= 2 or (after_dates and not education):
                details.append(line)
            elif not headings:
                headings.extend(_RESUME_SEPARATOR.split(line, maxsplit=1))
            else:
                headings.append(line)

        first, second = (headings + [None, None])[:2]
        if education:
            if second and (_RESUME_DEGREE.search(first) or
                           (_RESUME_SCHOOL.search(second) and not _RESUME_SCHOOL.search(first))):
                first, second = second, first
            entry = normalize_education({'school': first, 'degree': second, 'dates': dates})
        else:
            entry = normalize_experience({'title': first, 'organization': second, 'dates': dates,
                                          'description': ' '.join(details)})
        if any(entry.values()):
            entries.append(entry)
    return entries


def parse_resume(text):
    sections = {'header': []}
    section = 'header'
    for raw in text.splitlines():
        line = clean(raw.expandtabs(), 4000).strip()
        heading, _, content = line.partition(':')
        next_section = _RESUME_HEADINGS.get(heading.strip().lower())
        if next_section:
            section = next_section
            line = content.strip()
        if section != 'other':
            sections.setdefault(section, []).append(line)

    email = phone = location = None
    links = {}

    def consume_contact(match):
        nonlocal email, phone
        original = match.group()
        contact = original.rstrip('.,;)]>')
        if contact.lower().startswith(('www.', 'linkedin.com/', 'github.com/')):
            contact = 'https://' + contact
        if contact.lower().startswith(('http://', 'https://')):
            contact = contact[:500]
            try:
                host = urlparse(contact).hostname
            except ValueError:
                return original
            if not host:
                return original
            links[contact] = host
        elif '@' in contact:
            email = email or contact[:254]
        elif (7 <= sum(char.isdigit() for char in contact) <= 15
              and not _RESUME_DATES.fullmatch(contact)):
            phone = phone or clean(contact, 60, collapse=True)
        else:
            return original
        return ''

    header = []
    for key in ('header', 'contact'):
        for original in sections.get(key, []):
            line = _RESUME_CONTACT.sub(consume_contact, original)
            if line != original:
                line = re.sub(r'\b(?:e-?mail|phone|tel|mobile|website|linkedin|github):\s*',
                              '', line, flags=re.I)
            line = line.strip(' |•;,')
            if line.lower().startswith('location:'):
                location = text_value(line.partition(':')[2])
            elif key == 'header' and line.lower() not in ('', 'resume', 'résumé', 'curriculum vitae', 'cv'):
                header.append(line)

    website = next((link for link, host in links.items() if not is_social_host(host)), None)
    if website:
        del links[website]
    skills = []
    for line in sections.get('skills', []):
        for skill in re.split(r'[,;|•]|\s{2,}', _RESUME_BULLET.sub('', line)):
            add_unique(skills, text_value(skill))
    profile = {
        'url': None,
        'name': text_value(header[0]) if header else None,
        'headline': text_value(header[1]) if len(header) > 1 else None,
        'location': location,
        'about': text_value(' '.join(header[2:] + sections.get('about', [])), 4000),
        'experiences': resume_entries(sections.get('experiences', [])),
        'education': resume_entries(sections.get('education', []), education=True),
        'email': email,
        'phone': phone,
        'website': website,
        'links': list(links),
        'skills': skills,
    }
    if not any(profile.values()):
        die('could not identify profile data in the résumé PDF')
    return profile


def cmd_resume_pdf(args):
    if len(args) != 2 or args[1] not in ('json', 'text'):
        die('resume-pdf requires a local PDF file and json or text output mode')
    path, mode = args
    try:
        # Poppler reads the descriptor directly, so seek must not use a read buffer.
        with open(path, 'rb', buffering=0,
                  opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as pdf:
            if not stat.S_ISREG(os.fstat(pdf.fileno()).st_mode):
                die(f'résumé PDF must be a regular file: {path!r}')
            if b'%PDF-' not in pdf.read(1024):
                die(f'not a valid PDF: {path!r}')
            pdf.seek(0)
            try:
                result = subprocess.run(
                    ['pdftotext', '-layout', '-nopgbrk', '-enc', 'UTF-8', '-', '-'],
                    stdin=pdf, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    encoding='utf-8', errors='replace', timeout=5)
            except FileNotFoundError:
                die('missing dependency: pdftotext (Poppler is required for résumé PDFs)')
            except subprocess.TimeoutExpired:
                die('timed out extracting text from résumé PDF')
            except OSError as exc:
                die(f'cannot run pdftotext: {exc.strerror}')
    except OSError as exc:
        die(f'cannot read résumé PDF {path!r}: {exc.strerror}')

    if result.returncode:
        die(f'could not extract text from résumé PDF {path!r} (invalid, damaged, or password-protected)')
    if not any(char.isalnum() for char in result.stdout):
        die('résumé PDF contains no extractable text; scanned or image-only PDFs require OCR')
    profile = parse_resume(result.stdout)
    if mode == 'json':
        emit_json(profile)
    else:
        lines = linkedin_lines(profile, default_name='Résumé')
        lines.extend(labelled_lines([('Skills:', ', '.join(profile['skills']))]))
        sys.stdout.write('\n'.join(lines) + '\n')


# ---------------------------------------------------------------- Website

class WebsiteParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.level = 0
        self.title_level = None
        self.title_parts = []
        self.skip_level = None
        self.meta_description = None
        self.og_description = None
        self.og_title = None
        self.anchors = []
        self.open_anchors = []

    def handle_starttag(self, tag, attrs):
        if tag in VOID_TAGS:
            if tag == 'meta':
                attributes = dict(attrs)
                name = (attributes.get('name') or '').strip().lower()
                prop = (attributes.get('property') or '').strip().lower()
                content = attributes.get('content')
                if content:
                    if name == 'description' and self.meta_description is None:
                        self.meta_description = content
                    elif prop == 'og:description' and self.og_description is None:
                        self.og_description = content
                    elif prop == 'og:title' and self.og_title is None:
                        self.og_title = content
            return
        self.level += 1
        if tag in ('script', 'style', 'template') and self.skip_level is None:
            self.skip_level = self.level
        elif tag == 'title' and self.title_level is None:
            self.title_level = self.level
        elif tag == 'a' and self.skip_level is None:
            attributes = dict(attrs)
            href = (attributes.get('href') or '').strip()
            if href:
                anchor = {'level': self.level, 'href': href, 'text': []}
                self.anchors.append(anchor)
                self.open_anchors.append(anchor)

    def handle_data(self, data):
        if self.skip_level is not None:
            return
        if self.title_level is not None:
            self.title_parts.append(data)
        if self.open_anchors:
            self.open_anchors[-1]['text'].append(data)

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        if self.skip_level is not None and self.level == self.skip_level:
            self.skip_level = None
        elif self.title_level is not None and self.level == self.title_level:
            self.title_level = None
        if self.open_anchors and self.level == self.open_anchors[-1]['level']:
            self.open_anchors.pop()
        self.level -= 1


def parse_website_html(raw, page_url):
    parser = WebsiteParser()
    parser.feed(raw)
    parser.close()
    title = clean(''.join(parser.title_parts), 300, collapse=True)
    if not title and parser.og_title:
        title = clean(parser.og_title, 300, collapse=True)
    description = parser.meta_description or parser.og_description
    description = clean(description, 500, collapse=True) if description else ''
    base_host = (urlparse(page_url).hostname or '').lower()
    emails = []
    phones = []
    social = []
    pages = []
    for anchor in parser.anchors:
        href = anchor['href']
        if not href or href.startswith('#'):
            continue
        low = href.lower()
        if low.startswith('mailto:'):
            address = href[7:].split('?')[0].strip()
            if '@' in address:
                add_unique(emails, clean(address, 254, collapse=True))
            continue
        if low.startswith('tel:'):
            number = href[4:].split('?')[0].strip()
            if number:
                add_unique(phones, clean(number, 60, collapse=True))
            continue
        if low.startswith(('javascript:', 'data:', 'ftp:', 'file:')):
            continue
        if re.match(r'^[a-z][a-z0-9+.-]*:', href, re.I) and not low.startswith(('http://', 'https://', '//')):
            continue
        if href.startswith('//'):
            absolute = urljoin(page_url, href)
        elif re.match(r'^https?://', href, re.I):
            absolute = href
        elif href.startswith(('/', './', '../')):
            absolute = urljoin(page_url, href)
        elif re.match(r'^[\w-]+(\.[\w-]+)+(/|$)', href):
            absolute = 'https://' + href
        else:
            absolute = urljoin(page_url, href)
        try:
            parsed = urlparse(absolute)
            host = (parsed.hostname or '').lower()
        except ValueError:
            continue
        if parsed.scheme not in ('http', 'https') or not host:
            continue
        cleaned_url = clean(absolute, 500, collapse=True)
        if not cleaned_url:
            continue
        if is_social_host(host):
            add_unique(social, cleaned_url)
        elif host == base_host:
            link_text = clean(''.join(anchor['text']), 120, collapse=True).lower()
            haystack = (parsed.path + ' ' + link_text).lower()
            if re.search(r'contact|about|impressum|kontakt|imprint', haystack):
                add_unique(pages, cleaned_url)
    return {
        'url': page_url,
        'title': title or None,
        'description': description or None,
        'emails': emails[:5],
        'phones': phones[:5],
        'social': social[:15],
        'pages': pages[:15],
    }


def cmd_website_html(args):
    if len(args) != 2:
        die('website-html requires html-file url')
    raw = read_file(args[0])
    emit_json(parse_website_html(raw, args[1]))


# ---------------------------------------------------------------- Terminal rendering

def labelled_lines(pairs, width=11):
    lines = []
    for label, value in pairs:
        if value in (None, ''):
            continue
        lines.append(label.ljust(width) + value)
    return lines


def github_lines(profile):
    login = clean(profile.get('login'), 300)
    name = clean(profile.get('name'), 300) or login
    lines = [f'{name} @{login}', '------------------------------']
    lines.extend(labelled_lines([
        ('Bio:', clean(profile.get('bio'), 300)),
        ('Company:', clean(profile.get('company'), 300)),
        ('Location:', clean(profile.get('location'), 300)),
        ('Website:', clean(profile.get('blog'), 300)),
        ('Email:', clean(profile.get('email'), 300)),
        ('Twitter:', ('@' + clean(profile.get('twitter_username'), 300).lstrip('@'))
         if profile.get('twitter_username') else ''),
        ('Repos:', clean(profile.get('public_repos'), 300) if profile.get('public_repos') not in (None, '') else ''),
        ('Followers:', clean(profile.get('followers'), 300) if profile.get('followers') not in (None, '') else ''),
        ('Following:', clean(profile.get('following'), 300) if profile.get('following') not in (None, '') else ''),
        ('Joined:', clean(str(profile.get('created_at')).split('T')[0], 300) if profile.get('created_at') else ''),
    ]))
    lines.append(f'GitHub:    https://github.com/{login}')
    pinned = profile.get('pinned_repos') or []
    if isinstance(pinned, list) and pinned:
        lines.append('')
        lines.append('Pinned repos:')
        for repo in pinned:
            if not isinstance(repo, dict):
                continue
            name = clean(repo.get('name'), 200)
            if not name:
                continue
            meta = []
            if repo.get('language'):
                meta.append(clean(repo.get('language'), 100))
            if repo.get('stars') is not None:
                meta.append(f"{repo['stars']} stars")
            line = '  ' + name
            if meta:
                line += ' (' + ', '.join(meta) + ')'
            lines.append(line)
            description = clean(repo.get('description'), 300, collapse=True)
            if description:
                lines.append('    ' + description)
            url = clean(repo.get('url'), 500)
            if url:
                lines.append('    ' + url)
    commits = profile.get('recent_commits') or []
    if commits:
        lines.extend(['', 'Recent commits:'])
        for commit in commits:
            if not isinstance(commit, dict):
                continue
            date = clean(commit.get('author_date'), 100)
            repository = clean(commit.get('repository'), 200)
            sha = clean(commit.get('sha'), 7)
            message = clean(commit.get('message'), 300)
            lines.append(f'  {date}  {repository} {sha}  {message}')
            url = clean(commit.get('url'), 500)
            if url:
                lines.append('    ' + url)
    return lines


def linkedin_lines(profile, *, default_name='LinkedIn profile'):
    name = clean(profile.get('name'), 300) or default_name
    lines = [name]
    lines.extend(labelled_lines([
        ('Headline:', clean(profile.get('headline'), 300)),
        ('Location:', clean(profile.get('location'), 300)),
        ('About:', clean(profile.get('about'), 4000)),
        ('Website:', clean(profile.get('website'), 500)),
        ('Email:', clean(profile.get('email'), 300)),
        ('Phone:', clean(profile.get('phone'), 100)),
    ]))
    for link in profile.get('links') or []:
        lines.append('Link:      ' + clean(link, 500))
    experiences = profile.get('experiences') or []
    if isinstance(experiences, list) and experiences:
        lines.append('Experience:')
        for entry in experiences:
            if not isinstance(entry, dict):
                continue
            title = clean(entry.get('title'), 300)
            organization = clean(entry.get('organization'), 300)
            dates = clean(entry.get('dates'), 300)
            headline = title
            if organization:
                headline = f'{headline} at {organization}' if headline else organization
            if dates:
                headline = f'{headline} ({dates})' if headline else dates
            if not headline:
                continue
            lines.append('  - ' + headline)
            description = clean(entry.get('description'), 600, collapse=True)
            if description:
                lines.append('      ' + description)
    education = profile.get('education') or []
    if isinstance(education, list) and education:
        lines.append('Education:')
        for entry in education:
            if not isinstance(entry, dict):
                continue
            degree = clean(entry.get('degree'), 300)
            school = clean(entry.get('school'), 300)
            dates = clean(entry.get('dates'), 300)
            headline = degree
            if school:
                headline = f'{headline}, {school}' if headline else school
            if dates:
                headline = f'{headline} ({dates})' if headline else dates
            if headline:
                lines.append('  - ' + headline)
    url = clean(profile.get('url'), 500)
    if url:
        lines.append('LinkedIn:  ' + url)
    return lines


def website_lines(profile):
    pairs = [
        ('Website:', clean(profile.get('url'), 500)),
        ('Title:', clean(profile.get('title'), 300)),
        ('Description:', clean(profile.get('description'), 500, collapse=True)),
        ('Emails:', ', '.join(clean(item, 254) for item in (profile.get('emails') or []))),
        ('Phones:', ', '.join(clean(item, 60) for item in (profile.get('phones') or []))),
    ]
    lines = labelled_lines(pairs, width=13)
    for label, key in (('Profiles:', 'social'), ('Contact pages:', 'pages')):
        items = profile.get(key) or []
        if isinstance(items, list) and items:
            lines.append(label)
            for item in items:
                lines.append('  - ' + clean(item, 500))
    return lines


def cmd_render_terminal(args):
    if len(args) != 1:
        die('render-terminal requires a combined JSON file')
    doc = read_json(args[0], 'profile data')
    if not isinstance(doc, dict):
        die('profile data must be an object')
    parts = []
    if isinstance(doc.get('github'), dict):
        parts.append('\n'.join(github_lines(doc['github'])))
    if isinstance(doc.get('linkedin'), dict):
        parts.append('\n'.join(linkedin_lines(doc['linkedin'])))
    if isinstance(doc.get('website'), dict):
        parts.append('\n'.join(website_lines(doc['website'])))
    if not parts:
        die('profile has no data to display')
    sys.stdout.write('\n\n'.join(parts) + '\n')


def cmd_github_text(args):
    if len(args) != 1:
        die('github-text requires a GitHub JSON file')
    profile = read_json(args[0], 'GitHub profile')
    if not isinstance(profile, dict):
        die('GitHub profile must be an object')
    sys.stdout.write('\n'.join(github_lines(profile)) + '\n')


# ---------------------------------------------------------------- HTML export

def safe_href(url):
    value = (url or '').strip()
    low = value.lower()
    if low.startswith(('http://', 'https://', 'mailto:', 'tel:')):
        return value
    return None


def html_link(url, text=None, css_class=''):
    raw = clean(url, 1000)
    href = safe_href(raw)
    label = html.escape(clean(text if text is not None else raw, 1000), quote=True)
    if not href:
        return label
    class_attr = f' class="{html.escape(css_class, quote=True)}"' if css_class else ''
    return f'<a{class_attr} href="{html.escape(href, quote=True)}" rel="noopener noreferrer">{label}</a>'


def esc(value, limit=1000, collapse=False):
    return html.escape(clean(value, limit, collapse=collapse), quote=True)


def render_html_document(doc):
    gh = doc.get('github') if isinstance(doc.get('github'), dict) else None
    li = doc.get('linkedin') if isinstance(doc.get('linkedin'), dict) else None
    web = doc.get('website') if isinstance(doc.get('website'), dict) else None
    if not any((gh, li, web)):
        die('profile has no data to export')
    name = ''
    headline = ''
    location = ''
    if gh:
        name = clean(gh.get('name') or gh.get('login'), 300)
        headline = clean(gh.get('bio'), 500, collapse=True)
        location = clean(gh.get('location'), 300)
    if li:
        if not name:
            name = clean(li.get('name'), 300)
        if not headline:
            headline = clean(li.get('headline'), 300, collapse=True)
        if not location:
            location = clean(li.get('location'), 300)
    if not name and web:
        name = clean(web.get('title'), 300)
    if not name:
        name = 'Profile'

    header_links = []
    if gh and gh.get('login'):
        header_links.append(('GitHub', 'https://github.com/' + clean(gh.get('login'), 100)))
    if li and li.get('url'):
        header_links.append(('LinkedIn', li.get('url')))
    if web and web.get('url'):
        header_links.append(('Website', web.get('url')))

    parts = [
        '<!DOCTYPE html>',
        '<html lang="en">',
        '<head>',
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<title>{esc(name, 300)} - Profile</title>',
        '<style>',
        CSS,
        '</style>',
        '</head>',
        '<body>',
        '<main>',
        '<header class="hero">',
        f'<h1>{esc(name, 300)}</h1>',
    ]
    if headline:
        parts.append(f'<p class="headline">{esc(headline, 500)}</p>')
    if location:
        parts.append(f'<p class="location">{esc(location, 300)}</p>')
    if header_links:
        pills = ' '.join(html_link(url, label, 'pill') for label, url in header_links)
        parts.append(f'<p class="links">{pills}</p>')
    parts.append('</header>')

    if gh:
        parts.append('<section>')
        parts.append('<h2>GitHub</h2>')
        bio = clean(gh.get('bio'), 2000, collapse=True)
        if bio and bio != clean(headline, 500, collapse=True):
            parts.append(f'<p>{esc(bio, 2000)}</p>')
        stats = []
        for label, key in (('repositories', 'public_repos'), ('followers', 'followers'),
                           ('following', 'following')):
            value = gh.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                stats.append(f'<li><strong>{int(value)}</strong> {label}</li>')
        if stats:
            parts.append('<ul class="stats">' + ''.join(stats) + '</ul>')
        facts = []
        company = clean(gh.get('company'), 300)
        if company:
            facts.append(f'<li><span class="label">Company</span> {esc(company, 300)}</li>')
        gh_location = clean(gh.get('location'), 300)
        if gh_location:
            facts.append(f'<li><span class="label">Location</span> {esc(gh_location, 300)}</li>')
        if gh.get('blog'):
            facts.append(f'<li><span class="label">Website</span> {html_link(gh.get("blog"))}</li>')
        if gh.get('email'):
            email = clean(gh.get('email'), 254)
            facts.append(f'<li><span class="label">Email</span> '
                         f'{html_link("mailto:" + email, email)}</li>')
        twitter = clean(gh.get('twitter_username'), 100).lstrip('@')
        if twitter:
            facts.append(f'<li><span class="label">Twitter</span> '
                         f'{html_link("https://twitter.com/" + twitter, "@" + twitter)}</li>')
        if gh.get('created_at'):
            joined = clean(str(gh.get('created_at')).split('T')[0], 30)
            facts.append(f'<li><span class="label">Joined</span> {esc(joined, 30)}</li>')
        if facts:
            parts.append('<ul class="facts">' + ''.join(facts) + '</ul>')
        pinned = gh.get('pinned_repos') or []
        if isinstance(pinned, list) and pinned:
            parts.append('<h3>Pinned repositories</h3>')
            parts.append('<div class="cards">')
            for repo in pinned:
                if not isinstance(repo, dict):
                    continue
                repo_name = clean(repo.get('name'), 200)
                if not repo_name:
                    continue
                repo_url = repo.get('url') or (
                    f'https://github.com/{clean(gh.get("login"), 100)}/{repo_name}')
                meta = []
                if repo.get('language'):
                    meta.append(esc(repo.get('language'), 100))
                if isinstance(repo.get('stars'), (int, float)) and not isinstance(repo.get('stars'), bool):
                    meta.append(f"{int(repo['stars'])} stars")
                parts.append('<article class="card">')
                parts.append(f'<h4>{html_link(repo_url, repo_name)}</h4>')
                description = clean(repo.get('description'), 600, collapse=True)
                if description:
                    parts.append(f'<p>{esc(description, 600)}</p>')
                if meta:
                    parts.append('<p class="meta">' + ' &middot; '.join(meta) + '</p>')
                parts.append('</article>')
            parts.append('</div>')
        parts.append('</section>')

    if li:
        parts.append('<section>')
        parts.append('<h2>LinkedIn</h2>')
        li_name = clean(li.get('name'), 300)
        li_headline = clean(li.get('headline'), 300, collapse=True)
        if li_name and li_name != name:
            parts.append(f'<p class="role">{esc(li_name, 300)}</p>')
        if li_headline and li_headline != clean(headline, 500, collapse=True):
            parts.append(f'<p class="headline">{esc(li_headline, 300)}</p>')
        about = clean(li.get('about'), 4000, collapse=True)
        if about:
            parts.append(f'<p class="about">{esc(about, 4000)}</p>')
        contact = []
        if li.get('email'):
            email = clean(li.get('email'), 254)
            contact.append(f'<li><span class="label">Email</span> '
                           f'{html_link("mailto:" + email, email)}</li>')
        if li.get('phone'):
            phone = clean(li.get('phone'), 60)
            contact.append(f'<li><span class="label">Phone</span> '
                           f'{html_link("tel:" + phone, phone)}</li>')
        if li.get('website'):
            contact.append(f'<li><span class="label">Website</span> {html_link(li.get("website"))}</li>')
        for link in li.get('links') or []:
            contact.append(f'<li><span class="label">Link</span> {html_link(link)}</li>')
        if contact:
            parts.append('<ul class="facts">' + ''.join(contact) + '</ul>')
        experiences = li.get('experiences') or []
        if isinstance(experiences, list) and experiences:
            parts.append('<h3>Experience</h3>')
            parts.append('<ul class="timeline">')
            for entry in experiences:
                if not isinstance(entry, dict):
                    continue
                title = clean(entry.get('title'), 300)
                organization = clean(entry.get('organization'), 300)
                dates = clean(entry.get('dates'), 300)
                heading = esc(title, 300)
                if organization:
                    org = esc(organization, 300)
                    heading = f'{heading} <span class="muted">at {org}</span>' if heading else org
                parts.append('<li>')
                if heading:
                    parts.append(f'<p class="role">{heading}</p>')
                if dates:
                    parts.append(f'<p class="meta">{esc(dates, 300)}</p>')
                description = clean(entry.get('description'), 2000, collapse=True)
                if description:
                    parts.append(f'<p>{esc(description, 2000)}</p>')
                parts.append('</li>')
            parts.append('</ul>')
        education = li.get('education') or []
        if isinstance(education, list) and education:
            parts.append('<h3>Education</h3>')
            parts.append('<ul class="timeline">')
            for entry in education:
                if not isinstance(entry, dict):
                    continue
                degree = clean(entry.get('degree'), 300)
                school = clean(entry.get('school'), 300)
                dates = clean(entry.get('dates'), 300)
                heading = esc(degree, 300)
                if school:
                    school_text = esc(school, 300)
                    heading = f'{heading}, <span class="muted">{school_text}</span>' if heading else school_text
                parts.append('<li>')
                if heading:
                    parts.append(f'<p class="role">{heading}</p>')
                if dates:
                    parts.append(f'<p class="meta">{esc(dates, 300)}</p>')
                parts.append('</li>')
            parts.append('</ul>')
        if li.get('url'):
            parts.append(f'<p class="meta">Profile: {html_link(li.get("url"))}</p>')
        parts.append('</section>')

    if web:
        parts.append('<section>')
        parts.append('<h2>Website</h2>')
        title = clean(web.get('title'), 300)
        if web.get('url'):
            parts.append(f'<p class="role">{html_link(web.get("url"), title or web.get("url"))}</p>')
        elif title:
            parts.append(f'<p class="role">{esc(title, 300)}</p>')
        description = clean(web.get('description'), 1000, collapse=True)
        if description:
            parts.append(f'<p>{esc(description, 1000)}</p>')
        for label, key, prefix in (('Email', 'emails', 'mailto:'), ('Phone', 'phones', 'tel:')):
            items = [item for item in (web.get(key) or []) if item]
            if items:
                rows = ''.join(
                    f'<li><span class="label">{label}</span> {html_link(prefix + clean(item, 254), item)}</li>'
                    for item in items)
                parts.append('<ul class="facts">' + rows + '</ul>')
        for label, key in (('Profiles', 'social'), ('Contact pages', 'pages')):
            items = [item for item in (web.get(key) or []) if item]
            if items:
                parts.append(f'<h3>{label}</h3>')
                rows = ''.join(f'<li>{html_link(item)}</li>' for item in items)
                parts.append('<ul class="links-list">' + rows + '</ul>')
        parts.append('</section>')

    parts.extend([
        '<footer class="meta">Generated by pfetch</footer>',
        '</main>',
        '</body>',
        '</html>',
    ])
    return '\n'.join(parts) + '\n'


def cmd_render_html(args):
    if len(args) != 2:
        die('render-html requires combined JSON and output path')
    doc = read_json(args[0], 'profile data')
    if not isinstance(doc, dict):
        die('profile data must be an object')
    document = render_html_document(doc)
    try:
        with open(args[1], 'w', encoding='utf-8') as handle:
            handle.write(document)
    except OSError as exc:
        die(f'cannot write {args[1]}: {exc.strerror}')


COMMANDS = {
    'linkedin-url': cmd_linkedin_url,
    'website-url': cmd_website_url,
    'github-doc': cmd_github_doc,
    'github-text': cmd_github_text,
    'linkedin-html': cmd_linkedin_html,
    'resume-pdf': cmd_resume_pdf,
    'website-html': cmd_website_html,
    'render-terminal': cmd_render_terminal,
    'render-html': cmd_render_html,
}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        die('internal helper usage: pfetch_helper.py <command> [args]')
    COMMANDS[argv[1]](argv[2:])


if __name__ == '__main__':
    main(sys.argv)
