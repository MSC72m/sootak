"""Task 19 (Req 9.4) — automated module-boundary check for billing.

This is the executable boundary contract: it fails the build if the billing
module reaches across a forbidden boundary. Two independent guarantees are
enforced by static (AST) import analysis of ``src/sootak/modules/billing``:

1. **Feature-module isolation (Req 9.1) — whole package, no exceptions.**
   Billing must NOT import any *sibling feature module* (``auth`` / ``clients`` /
   ``transcription`` / ``intelligence``).

2. **App-internal isolation of the reusable core.** The billing *core* (the
   ``domain`` and ``application`` layers plus the pure ``infrastructure`` pieces
   ``base`` / ``models`` / ``repositories`` / ``payment_gateway``) must NOT import
   app internals (``sootak.common`` / ``sootak.platform``).

   The composition/wiring seam is explicitly exempt from guarantee (2) and listed
   in :data:`APP_INTERNAL_SEAM`: the ``workers/`` (registered by the host's
   taskiq/broker) and ``infrastructure/payment_adapters.py`` (concrete
   Zarinpal/Bale transport). These are the adapters a reuse project replaces; a
   host is expected to wire them, so they may see app internals. They are still
   bound by guarantee (1) — none may import a sibling feature module.

A mirrored, CI-grade contract is also declared for ``import-linter`` in
``pyproject.toml`` (``lint-imports``); this test is the source of truth and runs
under ``uv run pytest -m billing`` with no extra dependency.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest


pytestmark = pytest.mark.billing


_BILLING_ROOT = Path(__file__).resolve().parents[2] / "src" / "sootak" / "modules" / "billing"

# Sibling feature modules billing may never import (Req 9.1).
FORBIDDEN_FEATURE_MODULES = (
    "sootak.modules.auth",
    "sootak.modules.clients",
    "sootak.modules.transcription",
    "sootak.modules.intelligence",
)

# App internals the reusable core may never import.
APP_INTERNAL_PREFIXES = (
    "sootak.common",
    "sootak.platform",
)

# Composition/wiring seam: exempt from the app-internal rule (still bound by the
# feature-module rule). Paths are relative to the billing package root.
APP_INTERNAL_SEAM = frozenset(
    {
        "infrastructure/payment_adapters.py",
        # Concrete RateLimiterPort adapter (Task 27, BUG-17): a fixed-window
        # limiter on top of the platform Redis primitive. Like payment_adapters
        # it is a replaceable transport-level adapter wired by the host
        # composition root (app/bootstrap/billing_adapters.py); the billing
        # application layer only ever sees the injected RateLimiterPort. It is
        # therefore part of the wiring seam, not the reusable core.
        "infrastructure/rate_limiter.py",
    }
)


def _iter_billing_files() -> list[Path]:
    return sorted(
        p
        for p in _BILLING_ROOT.rglob("*.py")
        if "__pycache__" not in p.parts and "migrations" not in p.parts
    )


def _imported_modules(source: str) -> set[str]:
    """Return every fully-qualified module name imported by ``source``.

    Captures ``import a.b.c``, ``from a.b import c`` (module ``a.b``), and imports
    nested inside functions/`TYPE_CHECKING` blocks — an AST walk sees them all.
    """
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import (banned by ruff, none expected)
                continue
            if node.module:
                names.add(node.module)
                # also record the from-imported leaf targets as dotted paths
                names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _matches(module: str, prefixes: tuple[str, ...]) -> str | None:
    for prefix in prefixes:
        if module == prefix or module.startswith(prefix + "."):
            return prefix
    return None


def _rel(path: Path) -> str:
    return path.relative_to(_BILLING_ROOT).as_posix()


def test_billing_does_not_import_sibling_feature_modules() -> None:
    """Req 9.1: no billing file imports auth/clients/transcription/intelligence."""
    violations: list[str] = []
    for path in _iter_billing_files():
        for module in _imported_modules(path.read_text(encoding="utf-8")):
            hit = _matches(module, FORBIDDEN_FEATURE_MODULES)
            if hit:
                violations.append(f"{_rel(path)} imports {module} (forbidden: {hit})")
    assert not violations, "billing imports a sibling feature module:\n" + "\n".join(violations)


def test_billing_core_does_not_import_app_internals() -> None:
    """The reusable core (domain/application/pure-infra) has no app-internal imports."""
    violations: list[str] = []
    for path in _iter_billing_files():
        rel = _rel(path)
        if rel in APP_INTERNAL_SEAM or rel.startswith("workers/"):
            continue
        for module in _imported_modules(path.read_text(encoding="utf-8")):
            hit = _matches(module, APP_INTERNAL_PREFIXES)
            if hit:
                violations.append(f"{rel} imports {module} (forbidden: {hit})")
    assert not violations, (
        "billing core reached an app internal (sootak.common/sootak.platform):\n"
        + "\n".join(violations)
    )


def test_boundary_detector_actually_flags_a_forbidden_import() -> None:
    """The detector must catch a forbidden import — proves the check can go RED.

    Guards against a broken/no-op scanner: feed source that violates each rule and
    assert it is detected. (This is the permanent counterpart to the manual TDD
    demonstration of injecting a real forbidden import into a billing file.)
    """
    sample = (
        "import sootak.modules.transcription.infrastructure.models\n"
        "from sootak.platform.db.base import Base\n"
        "from sootak.common.config import get_settings\n"
    )
    modules = _imported_modules(sample)

    feature_hits = [m for m in modules if _matches(m, FORBIDDEN_FEATURE_MODULES)]
    internal_hits = [m for m in modules if _matches(m, APP_INTERNAL_PREFIXES)]

    assert feature_hits, "detector failed to flag a forbidden feature-module import"
    assert internal_hits, "detector failed to flag a forbidden app-internal import"


_FEATURE_ROOT = _BILLING_ROOT.parent


def test_feature_modules_do_not_import_transport_layer() -> None:
    """No feature module may import the transport layer ``sootak.app.api.*``
    (transport depends on features, never the reverse). Guards the
    schemas-move regression. ``sootak.app.bootstrap`` factories are
    the documented wiring seam feature workers already call; they are not
    transport and are exempt here."""
    violations: list[str] = []
    for path in sorted(_FEATURE_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts or "node_modules" in path.parts:
            continue
        for module in _imported_modules(path.read_text(encoding="utf-8")):
            if module == "sootak.app.api" or module.startswith("sootak.app.api."):
                violations.append(f"{path.relative_to(_FEATURE_ROOT)} imports {module}")
    assert not violations, "feature module imports transport layer:\n" + "\n".join(violations)
