PREFIX ?= $(HOME)/.local
BINDIR ?= $(PREFIX)/bin

.PHONY: install uninstall check test
install:
	install -d "$(DESTDIR)$(BINDIR)"
	install -m 755 pfetch "$(DESTDIR)$(BINDIR)/pfetch"

uninstall:
	rm -f "$(DESTDIR)$(BINDIR)/pfetch"

check:
	bash -n pfetch
	@if command -v shellcheck >/dev/null 2>&1; then shellcheck pfetch; else echo 'shellcheck not installed; syntax check only'; fi

test: check
	python3 -m unittest discover -s tests -v
