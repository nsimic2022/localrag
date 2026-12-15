## What and why

<!-- What does this change, and why is it needed? Link the issue if there is one. -->

## Checklist

- [ ] `ruff check .` and `pytest` pass
- [ ] Tests added or updated (cleanup rules: a before/after sample in `tests/`)
- [ ] No user data is deleted; long jobs still resume after Ctrl+C
- [ ] `VERSION` in `clean_md.py` bumped if cleanup output changes
- [ ] `GUIDE.md` / `CHANGELOG.md` updated if behaviour or options changed
- [ ] No personal paths, hostnames, IPs or keys
