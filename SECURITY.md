# Security Policy

## Reporting a vulnerability

Please report suspected vulnerabilities privately through GitHub's
"Report a vulnerability" advisory flow on this repository, rather than by
opening a public issue. Include the affected component, reproduction steps,
and the impact you observed. We aim to acknowledge reports within a few
working days and to coordinate disclosure once a fix is available.

Do not include real credentials, tokens, or production data in any report.

## Supported versions

Only the latest `main` branch is supported with security fixes. There are no
maintained release branches yet.

## Hardening notes for operators

- Production (`APP_ENV=prod`) refuses to start with placeholder or empty
  critical secrets (`JWT_SECRET`, `INTERNAL_ADMIN_SECRET`, bot/payment/Zarinpal
  credentials, default Postgres/RabbitMQ/S3 credentials). See
  `sootak.common.config.validate_critical_config`.
- `/v1/internal/admin/*` requires the `X-Internal-Admin-Token` header matching
  `INTERNAL_ADMIN_SECRET` and fails closed (401) when it is unset.
- Secrets belong only in the deployment environment (`.env`, never committed).
  CI runs a gitleaks scan over the full history; see `.gitleaks.toml` for the
  narrow allowlist (`.env.example` placeholders and clearly-fake test tokens).

## Scope

Reports about the API, mini-app authentication, billing/payment flows, and
the worker pipeline are in scope. Issues in third-party dependencies should
also be reported upstream; flag them here if they affect sootak.
