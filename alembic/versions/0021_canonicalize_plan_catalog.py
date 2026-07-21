"""canonicalize plan catalog

Cleans up the corrupted ``plans`` catalog and establishes a SINGLE canonical
3-plan catalog with consistent ids and 30-day validity:

    plan_basic       Basic       tier basic         500 credits    50000 toman  30d
    plan_pro         Pro         tier pro          2000 credits   150000 toman  30d
    plan_enterprise  Enterprise  tier enterprise  10000 credits   600000 toman  30d

Historically the table accumulated colliding rows with mixed id conventions
(``pln_basic`` / ``pln_pro`` / ``pln_enterprise`` from the 0016 seed alongside a
stray ``plan_pro`` row with wrong 1000/100000 values). This migration:

1. Upserts the 3 canonical plans (INSERT ... ON CONFLICT DO UPDATE) so both
   fresh and existing databases converge on identical values. The pre-existing
   ``plan_pro`` row keeps its id but has its credits/price corrected to
   2000/150000.
2. Repoints foreign keys on ``subscriptions.plan_id`` and ``transactions.plan_id``
   from every legacy id to its canonical id
   (pln_basic -> plan_basic, pln_pro -> plan_pro, pln_enterprise -> plan_enterprise).
3. Deletes the now-orphaned legacy duplicate plan rows.

The migration is idempotent: re-running it is a no-op once the catalog is
canonical.

Spec: ``.kiro/specs/production-readiness-billing`` — canonical 3-plan catalog.

Revision ID: 0021_canonicalize_plan_catalog
Revises: 0020_add_transaction_ref_id
Create Date: 2026-07-20
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0021_canonicalize_plan_catalog"
down_revision: str | None = "0020_add_transaction_ref_id"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


# Canonical catalog — the single source of truth for the 3 plans.
# Each entry: (id, name, name_fa, tier, credits, price_toman, validity_days, features_json)
_CANONICAL_PLANS: tuple[tuple[str, str, str, str, int, int, int, str], ...] = (
    (
        "plan_basic",
        "Basic",
        "پایه",
        "basic",
        500,
        50000,
        30,
        '{"ai_features_enabled": false, "requests_per_hour": 50, '
        '"concurrent_jobs": 2, "priority_processing": false}',
    ),
    (
        "plan_pro",
        "Pro",
        "حرفه‌ای",
        "pro",
        2000,
        150000,
        30,
        '{"ai_features_enabled": true, "requests_per_hour": 100, '
        '"concurrent_jobs": 5, "priority_processing": false}',
    ),
    (
        "plan_enterprise",
        "Enterprise",
        "سازمانی",
        "enterprise",
        10000,
        600000,
        30,
        '{"ai_features_enabled": true, "requests_per_hour": 500, '
        '"concurrent_jobs": 20, "priority_processing": true}',
    ),
)

# Legacy id -> canonical id mapping used to repoint foreign keys.
_LEGACY_TO_CANONICAL: dict[str, str] = {
    "pln_basic": "plan_basic",
    "pln_pro": "plan_pro",
    "pln_enterprise": "plan_enterprise",
}


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Upsert the canonical plans. ON CONFLICT DO UPDATE makes this idempotent
    #    and also corrects the values of any pre-existing canonical-id row (e.g.
    #    the stray plan_pro at 1000/100000 becomes 2000/150000).
    upsert = sa.text(
        """
        INSERT INTO plans (
            id, name, name_fa, tier, credits, price_toman,
            validity_period_days, features, is_active, updated_at
        )
        VALUES (
            :id, :name, :name_fa, :tier, :credits, :price_toman,
            :validity_period_days, CAST(:features AS jsonb), true, now()
        )
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            name_fa = EXCLUDED.name_fa,
            tier = EXCLUDED.tier,
            credits = EXCLUDED.credits,
            price_toman = EXCLUDED.price_toman,
            validity_period_days = EXCLUDED.validity_period_days,
            features = EXCLUDED.features,
            is_active = true,
            updated_at = now()
        """
    )
    for (
        plan_id,
        name,
        name_fa,
        tier,
        credits,
        price_toman,
        validity_period_days,
        features,
    ) in _CANONICAL_PLANS:
        bind.execute(
            upsert,
            {
                "id": plan_id,
                "name": name,
                "name_fa": name_fa,
                "tier": tier,
                "credits": credits,
                "price_toman": price_toman,
                "validity_period_days": validity_period_days,
                "features": features,
            },
        )

    # 2. Repoint foreign keys from legacy ids to canonical ids. Guarded so we
    #    never repoint onto ourselves (idempotent when already canonical).
    repoint = sa.text(
        "UPDATE {table} SET plan_id = :canonical "
        "WHERE plan_id = :legacy AND :legacy <> :canonical"
    )
    for legacy_id, canonical_id in _LEGACY_TO_CANONICAL.items():
        for table in ("subscriptions", "transactions"):
            bind.execute(
                sa.text(repoint.text.format(table=table)),
                {"legacy": legacy_id, "canonical": canonical_id},
            )

    # 3. Delete the now-orphaned legacy duplicate plan rows.
    bind.execute(
        sa.text("DELETE FROM plans WHERE id = ANY(:legacy_ids)"),
        {"legacy_ids": list(_LEGACY_TO_CANONICAL.keys())},
    )


def downgrade() -> None:
    # This is an idempotent, forward-only data cleanup: the corrupted legacy
    # rows and their inconsistent values cannot be faithfully reconstructed, and
    # repointed foreign keys are intentionally not un-pointed. Downgrade is a
    # deliberate no-op so `alembic downgrade` remains operable.
    pass
