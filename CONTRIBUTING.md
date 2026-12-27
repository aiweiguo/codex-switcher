# Contributing to Codex Switcher

Thank you for contributing! We aim to keep **Codex Switcher** minimal, auditable, fast, and free of third-party dependencies.

## Guiding Principles

1. **Zero third-party dependencies**:
   - `codex_switcher.py` uses only the Python 3.9+ standard library.
   - `macos/Sources/*.swift` uses only Apple system frameworks (`AppKit`, `SwiftUI`, `Combine`, `Charts`, `Carbon`, `CryptoKit`, `ServiceManagement`, `Foundation`).
2. **Never leak or log credentials**: No tokens, full JWTs, or raw subprocess stderr containing secrets may enter logs, UI state, diagnostics, or tests.
3. **Fail-closed safety**: Unknown quota stays unknown (never assume 100%). Corrupt config/state or leftover `pending.json` blocks mutations until manually repaired/recovered.

## Local Development Setup

- macOS 14.0+ (Apple Silicon)
- Xcode Command Line Tools (`xcode-select --install`)
- Python 3.9+ (both `/usr/bin/python3` and Homebrew Python 3.14 are tested)

```bash
git clone https://github.com/aiweiguo/codex-switcher.git
cd codex-switcher

# Run full unit test suite (strict ResourceWarning check)
/usr/bin/python3 -W error::ResourceWarning -m unittest test_switcher.py test_panel.py test_gui_api.py

# Build & sign .app and .dmg
bash scripts/build_app.sh

# Or run tests + build + overwrite-install + launch in one command
bash scripts/release_install.sh
```

## SwiftUI Note

When compiling directly with `swiftc` from Command Line Tools (without full Xcode macro plugins), avoid `@State` macro usage in `macos/Sources/*.swift` and prefer `@StateObject` / `@ObservedObject` with lightweight `ObservableObject` view models so builds succeed cleanly across all macOS CLT toolchains.

## Pull Request Checklist

- [ ] All unit tests pass with `-W error::ResourceWarning` on Python 3.9+ (zero warnings).
- [ ] `bash scripts/build_app.sh` (or `swiftc` check) compiles with zero warnings/errors.
- [ ] New behavior includes unit tests using synthetic/mock credentials only (never real `auth.json` or Keychain entries).
- [ ] Documentation (`README.md`, `README_EN.md`, `CHANGELOG.md`) is updated if user-facing behavior changes.
- [ ] No personal paths, tokens, or internal files are included in the diff.
