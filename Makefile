PREFIX ?= $(HOME)/.local
BINDIR ?= $(PREFIX)/bin

.PHONY: install uninstall check test
install:
	install -d "$(DESTDIR)$(BINDIR)"
	install -m 755 pfetch "$(DESTDIR)$(BINDIR)/pfetch"
	install -d "$(DESTDIR)$(BINDIR)/lib"
	install -m 644 lib/pfetch_helper.py "$(DESTDIR)$(BINDIR)/lib/pfetch_helper.py"

uninstall:
	rm -f "$(DESTDIR)$(BINDIR)/pfetch" "$(DESTDIR)$(BINDIR)/lib/pfetch_helper.py"

check:
	bash -n pfetch
	python3 -m py_compile lib/pfetch_helper.py
	@if command -v shellcheck >/dev/null 2>&1; then shellcheck pfetch; else echo 'shellcheck not installed; syntax check only'; fi

test: check
	python3 -m unittest discover -s tests -v
