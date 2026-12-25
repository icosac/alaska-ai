# Tool configuration

Ruff, Pyright and pre-commit settings for the whole repository. The commands that use them
are in the main README's [Development](../README.md#development) section:

```bash
.venv/bin/ruff check --fix . && .venv/bin/ruff format .
.venv/bin/pyright
```

The settings live in this folder rather than in `pyproject.toml`, which only holds two
pointers:

```toml
[tool.ruff]
extend = ".dev-config/ruff.toml"

[tool.pyright]
extends = ".dev-config/pyrightconfig.json"
```

Both tools follow these on their own, so `ruff`, `pyright` and editor
language servers all work with no extra flags.

Pre-commit has no such pointer, so its commands need the path to `.pre-commit-config.yaml`.
`install` saves the path in the git hooks, so `git commit` (ruff, pyright) and `git push`
(pytest) need nothing extra:

```bash
.venv/bin/pre-commit install -c .dev-config/.pre-commit-config.yaml
```

**NOTICE** that the Ruff and Pyright files resolve relative paths **differently**:

| file | paths resolve against | so `include`/`exclude` are written as |
| --- | --- | --- |
| `.dev-config/ruff.toml` | the project root | `src`, `.venv`, … |
| `.dev-config/pyrightconfig.json` | **its own directory** | `../src`, `../.venv`, … |

If you drop the `../` prefixes in the Pyright config it will match nothing, analyze
**zero files, and still exit 0** — a passing check that verified nothing. Keep the
prefixes when editing that file.
