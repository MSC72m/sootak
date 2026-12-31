# Contributing

## Development setup

Requirements: Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev
cp .env.example .env   # fill in local values; never commit .env
```

## Checks

Run the same checks as CI before opening a pull request:

```bash
uv run ruff check .
uv run mypy src
uv run pytest -q tests -n auto
```

Frontend (mini-app) checks run from
`src/sootak/modules/miniapp/frontend` with `npm ci`, `npm run build`, and
`npm run lint`.

## Ground rules

- Keep changes focused; one concern per pull request.
- Add or update tests for behavior changes, especially around auth, billing,
  and configuration validation.
- Never commit real secrets. Test fixtures must use obviously fake values
  (see the allowlist in `.gitleaks.toml`); CI scans for leaked credentials.
- Match the surrounding code style and module boundaries (`src/sootak/modules/*`
  for features, `src/sootak/platform/*` for shared infrastructure,
  `src/sootak/common/*` for config).
- Describe user-visible behavior changes in the pull request body.

## Reporting bugs and security issues

Open an issue for ordinary bugs. For suspected vulnerabilities, follow
`SECURITY.md` and report privately instead of opening a public issue.
