## Summary

Briefly describe the problem and the changes introduced by this PR.

## Checklist

- [ ] No third-party dependencies added (Python stdlib + Apple system frameworks only)
- [ ] Zero credentials, personal paths, or internal files included
- [ ] `python3 -W error::ResourceWarning -m unittest test_switcher.py test_panel.py test_gui_api.py` passes with 0 warnings
- [ ] macOS Swift compilation succeeds cleanly with 0 warnings/errors
- [ ] Updated `README.md` / `README_EN.md` / `CHANGELOG.md` if user-facing behavior changed
