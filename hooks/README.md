# hooks

- `hooks.json` is the host hook configuration. It runs a short session-start
  reminder and does not change scientific state.
- `commit-msg`, `pre-commit`, `pre-push` and `gate.conf` are repository
  development guards for this checkout. They are not loaded as host hooks.
