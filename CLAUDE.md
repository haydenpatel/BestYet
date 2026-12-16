# BestYet

Follow the dev practices named in the user-level `CLAUDE.md`. Repo-specific rules go below.

- Never commit on or push to main. One worktree and branch per issue, a PR that closes it, squash merge once `test` is green.
- Never merge unless the user names the PR.
- Public repo: everything committed or posted is generic (no real hostnames, ids, names, keys, and no mention of private sibling repos or tools).

## Repo specifics
- Run: see the README (Configuration, then run the app).
- Test: `ruff check . && ruff format --check . && pytest`. Unit tests mock Grist. Anything that writes to a real document goes through the `TEST`-name guard in `tests/` and never runs against production.
