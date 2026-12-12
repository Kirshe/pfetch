# pfetch

A small Bash CLI that shows a GitHub profile beside its avatar in your terminal.
Uses `curl` and `jq` for profiles, and optionally `chafa` for images.

```text
       .::---::.                  The Octocat @octocat
     .+########+.                 ------------------------------
     ###########                 Company:   @github
      #########                  Location:  San Francisco
       +#####+                   Repos:     8
                                 Followers: 100
                                 Following: 9
                                 Joined:    2011-01-25
                                 GitHub:    https://github.com/octocat
```

Illustrative output; actual avatars and profile values come from GitHub.

## Install

Requires Bash 3.2+, `curl`, and `jq`. Install `chafa` (1.14+ recommended) for
avatars. `tput` is optional; without it, the layout assumes an 80×24 terminal.

```bash
# Debian / Ubuntu
sudo apt install curl jq chafa

# macOS (Homebrew)
brew install jq chafa

# Run from this checkout
./pfetch octocat

# Or install to ~/.local/bin (ensure it is on your PATH)
make install
pfetch octocat
```

You can choose another destination with `make install PREFIX=/usr/local`.
`make uninstall` removes the executable from the selected destination.
Linux and macOS are the intended platforms; Windows needs WSL or a compatible
Unix environment. The CLI uses only these system tools.

## Usage

```bash
pfetch torvalds
pfetch github octocat
pfetch https://github.com/octocat
pfetch octocat --image ascii
pfetch octocat --image sixel
pfetch octocat --no-image
pfetch octocat --json
pfetch octocat --refresh
pfetch octocat --offline
```

`--image auto` is the default. Chafa selects native graphics using its terminal
environment detection (including Sixel, Kitty, or iTerm where recognized), with
monochrome ASCII as the fallback. Active terminal probing is disabled, so use
`--image sixel` to override detection on a known Sixel terminal. Multiplexer
support depends on your terminal and Chafa configuration. Forced Sixel assumes
the terminal supports it; an unsupported terminal may simply show no image.

ASCII output uses only ASCII image characters. Wide terminals place the picture
on the left; narrow terminals stack the picture above the profile. Missing
Chafa, failed downloads, and failed image decoding fall back to profile text.
Image rendering never runs for redirected stdout or `TERM=dumb`, even with an
explicit image option. JSON output contains the GitHub API response and never
includes an image. Diagnostics go to stderr.

## Cache and authentication

Profiles and avatars live under
`${XDG_CACHE_HOME:-$HOME/.cache}/pfetch/github/<username>/`. Profiles are fresh
for one hour; override with `PFETCH_CACHE_TTL` (seconds). `--refresh` bypasses
freshness and redownloads an avatar when images are enabled. `--offline` makes
no network requests and labels the cached result as potentially stale on stderr.
Avatars are fetched lazily when image output is needed, then reused until their
URL changes or `--refresh` is used. To remove cached data, delete that directory.

GitHub allows public profile requests without authentication. Set `GITHUB_TOKEN`
in your environment for authenticated requests. The token is passed to curl
through stdin, never written to the cache or passed as a command-line argument,
and is sent only to `api.github.com`. Avoid putting tokens directly in shell
history. No private profile fields are requested.

Public text is stripped of terminal controls before display. API and avatar
requests have timeouts and download limits; avatar downloads are restricted to
GitHub's avatar host. Images are decoded by your installed Chafa, so keep that
dependency updated.

## LinkedIn

This release implements GitHub. LinkedIn's standard API supports a signed-in
member's limited profile through OpenID Connect; it does not offer arbitrary
public profile lookup by username. `pfetch linkedin ...` explains this limitation.
An authenticated LinkedIn integration is a separate future milestone.

References: [GitHub users API](https://docs.github.com/en/rest/users/users),
[LinkedIn OpenID Connect](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2),
[Chafa options](https://hpjansson.org/chafa/man/).

## Development

```bash
make test
```

Tests need Python 3 and the runtime dependencies. They use isolated temporary
caches and mocked HTTP requests; terminal tests run through a pseudo-terminal.
`make check` checks Bash syntax and runs ShellCheck when installed.

`pfetch` is also used as a name by an unrelated system-information fetch tool.
If that is already installed, run this checkout as `./pfetch` or choose which
executable appears first on your PATH.
