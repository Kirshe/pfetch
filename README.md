# pfetch

A small Bash + Python CLI that shows a person's public profile in your terminal:
GitHub (with avatar, contact fields, and optional pinned repositories and recent
commits), a public LinkedIn profile, a local résumé PDF, or a personal website.
It can merge public profiles and export them as a single self-contained HTML file.

```text
       .::---::.                  The Octocat @octocat
     .+########+.                 ------------------------------
     ###########                 Bio:       Hello world
      #########                  Company:   @github
       +#####+                   Location:  San Francisco
                                 Website:   https://github.blog
                                 Repos:     8
                                 Followers: 100
                                 Following: 9
                                 Joined:    2011-01-25
                                 GitHub:    https://github.com/octocat
```

Illustrative output; actual avatars and profile values come from GitHub.

## Install

Requires Bash 3.2+, `curl`, `jq`, and `python3`. Install `chafa` (1.14+
recommended) for avatars. `tput` is optional; without it, the layout assumes
an 80×24 terminal. For résumé PDFs, install `pdftotext` (`poppler-utils` on
Debian/Ubuntu, `poppler` on Homebrew).

```bash
# Debian / Ubuntu
sudo apt install curl jq python3 chafa

# macOS (Homebrew)
brew install jq chafa

# Run from this checkout
./pfetch octocat

# Or install to ~/.local/bin (ensure it is on your PATH)
make install
pfetch octocat
```

`make install` installs `pfetch` and its helper module under
`$(PREFIX)/lib/pfetch_helper.py`; `make install PREFIX=/usr/local` chooses
another destination and `make uninstall` removes both files.
Linux and macOS are the intended platforms; Windows needs WSL or a compatible
Unix environment.

## Commands

```bash
# GitHub (default for a username or GitHub URL)
pfetch torvalds
pfetch git octocat
pfetch git octocat --expanded
pfetch https://github.com/octocat
pfetch octocat --image ascii
pfetch octocat --image sixel
pfetch octocat --no-image
pfetch octocat --json
pfetch octocat --refresh
pfetch octocat --offline

# LinkedIn public profile
pfetch linkedin /in/name

# Local résumé PDF
pfetch resume ./resume.pdf
pfetch resume ./resume.pdf --json

# Personal website
pfetch website https://example.com

# Merged profile (GitHub required; LinkedIn/website optional)
pfetch show octocat --linkedin /in/name --website https://example.com

# Self-contained static HTML export
pfetch export octocat --linkedin https://www.linkedin.com/in/name --website https://example.com --html profile.html
```

### GitHub

`pfetch git <user>` prints name, login, bio, company, location, website,
public email, Twitter handle, repository/follower/following counts, and join
date. `pfetch github <user>` and `pfetch <user>` are equivalent. `--json`
returns the GitHub API profile object.

`--expanded` adds up to six pinned repositories and five recent public
commits by the user, with repository, message, author timestamp, and link.
GitHub searches default branches only, and author timestamps are not push
times. Expanded JSON adds `pinned_repos` and `recent_commits` arrays. If either
lookup fails, pfetch warns and still shows the profile. The pinned-repo request
goes to the public profile page without `GITHUB_TOKEN`.

`--image auto` is the default. Chafa selects native graphics using its terminal
environment detection (including Sixel, Kitty, or iTerm where recognized), with
monochrome ASCII as the fallback. Active terminal probing is disabled, so use
`--image sixel` to override detection on a known Sixel terminal. ASCII output
uses only ASCII image characters. Wide terminals place the picture on the left;
narrow terminals stack the picture above the profile. Missing Chafa, failed
downloads, and failed image decoding fall back to profile text. Image rendering
never runs for redirected stdout or `TERM=dumb`, even with an explicit image
option. JSON output never includes an image. Diagnostics go to stderr.

### LinkedIn

`pfetch linkedin <profile>` accepts `in/name`, `/in/name`, or a full LinkedIn
profile URL. `--linkedin` accepts the same forms in `show` and `export`. The
command displays name, headline, location, about, experience, education, and
contact links using JSON-LD and rendered profile sections.

Live requests use a Chrome user agent and request HTML in English. LinkedIn
can still return HTTP 999/403/429, a login wall, or different markup. A blocked
standalone lookup exits non-zero; in `show`/`export` it warns and the other
sources still render.

**ToS note:** LinkedIn's User Agreement §8.2 prohibits scripts, robots, or
crawlers from scraping profiles, and its `robots.txt` disallows `/` for generic
agents. See [docs/linkedin-tos.md](docs/linkedin-tos.md) for details.

### Résumé PDF

`pfetch resume FILE.pdf` reads a local PDF and displays recognizable résumé
fields in the same format as LinkedIn: name and contact information, summary,
experience, education, and skills. Add `--json` for structured output.
Extraction works best with selectable text and conventional section headings;
scanned PDFs need OCR first. The PDF is never uploaded.

### Website

`pfetch website <url>` prints the page `<title>`, meta description
(`description` or `og:description`), emails (`mailto:`), phones (`tel:`), social
profile links, and same-site contact/about links resolved to absolute URLs.

### Merged profile and HTML export

`pfetch show` fetches GitHub (including pinned repositories) and merges any
`--linkedin` and `--website` sources. `--offline` uses
the cached GitHub profile and skips LinkedIn and website lookups. `--json`
emits a combined document:
`{ "github": {...}, "linkedin": {...}, "website": {...} }` with only the
successful sources present.

`pfetch export ... --html out.html` writes the same merged profile as one
static HTML file: inline CSS only, no scripts, no external stylesheets, fonts,
or images, and no network requests when opened. All remote text is HTML-escaped
and links are restricted to `http`, `https`, `mailto`, and `tel`. LinkedIn or
website failures still produce an HTML file with the remaining sources.

## Cache and authentication

GitHub profiles, pinned repositories, recent commits, and avatars live under
`${XDG_CACHE_HOME:-$HOME/.cache}/pfetch/github/<username>/`. Profile and
expanded data are fresh for one hour; override with `PFETCH_CACHE_TTL` (seconds).
`--refresh` bypasses freshness and redownloads an avatar when images are
enabled. `--offline` makes no network requests and labels the cached GitHub
result as potentially stale on stderr. Avatars are fetched lazily when image
output is needed, then reused until their URL changes or `--refresh` is used.
LinkedIn and website lookups are not cached. To remove cached data, delete that
directory.

GitHub allows public profile requests without authentication. Set `GITHUB_TOKEN`
in your environment for authenticated API requests. The token is passed to curl
through stdin, never written to the cache or passed as a command-line argument,
and is sent only to `api.github.com`. Avoid putting tokens directly in shell
history. No private profile fields are requested.

Public text is stripped of terminal controls before display. API, LinkedIn,
website, and avatar requests have timeouts and download limits; avatar
downloads are restricted to GitHub's avatar host. Images are decoded by your
installed Chafa, so keep that dependency updated.

## Development

```bash
./check.sh     # single gate: syntax checks + offline fixture test suite
make test      # same tests via make
```

Tests need Python 3, `curl`, `jq`, and the runtime dependencies. They use
isolated temporary caches, mocked HTTP requests via a fake `curl`, and recorded
fixtures under `tests/fixtures/`; no test touches the network. Terminal tests
run through a pseudo-terminal. `./check.sh` uses `pytest` when installed and
otherwise falls back to `python3 -m unittest`. `make check` checks Bash syntax,
helper syntax, and ShellCheck when installed.

`pfetch` is also used as a name by an unrelated system-information fetch tool.
If that is already installed, run this checkout as `./pfetch` or choose which
executable appears first on your PATH.

References: [GitHub users API](https://docs.github.com/en/rest/users/users),
[LinkedIn User Agreement](https://www.linkedin.com/legal/user-agreement),
[LinkedIn OpenID Connect](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2),
[Chafa options](https://hpjansson.org/chafa/man/).
