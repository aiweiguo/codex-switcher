# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `1.7.x` (latest) | ✅ Yes |
| `< 1.7.0` | ❌ Please upgrade to the latest release |

## Security Architecture & Boundaries

- **Credential storage**: Account snapshots (`~/.codex/auth.json`) are stored exclusively in the local macOS Keychain (`service: com.aiweko.codex-switcher`) via native `Security.framework` (`SecItem*` APIs). Credentials are never passed on command-line arguments and never transmitted to any third-party server.
- **No-secret polling**: The dashboard UI (`ui-state`), `refresh-current`, `history`, `export-diag`, and `export-profile` never read Keychain entries and never emit access/refresh/id tokens.
- **Plaintext boundary**: Codex itself stores the active login in `~/.codex/auth.json`. During atomic account switching, a temporary `0600` file (`.auth.*.tmp`) is created exclusively in `~/.codex/`, fsynced, atomically renamed over `auth.json`, and cleaned up on normal/error exits. Hard kills (`kill -9` / power loss) may leave `.auth.*.tmp` and `pending.json`, which trigger a write lock until manually cleaned and recovered.
- **State files**: All files under `~/.codex-switcher/` (`state.json`, `config.json`, `pending.json`, `last_error.json`, `history.jsonl`, `watch.log`) are written with `0600` permissions and contain no tokens.
- **In-app self-updater**: Downloads are restricted to HTTPS URLs hosted on `github.com`, `api.github.com`, or `*.githubusercontent.com`. Every DMG is checked against `SHA256SUMS.txt` using `CryptoKit.SHA256` and verified with `codesign --verify --deep --strict` before replacing `/Applications/Codex Switcher.app`.
- **No shell injection**: Custom `ignite_command` and `resume_command` entries must be explicit executable + argument arrays and are always invoked with `shell=False`.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report vulnerabilities privately via **GitHub Security Advisories** (`Security` tab → `Report a vulnerability` on this repository). Include:
1. Affected version and macOS version.
2. Steps to reproduce (using redacted/synthetic data — **never attach real tokens, `auth.json`, or unmasked Keychain dumps**).
3. Impact assessment and any suggested remediation.

We aim to acknowledge reports within 48 hours and provide a fix or mitigation plan promptly.
