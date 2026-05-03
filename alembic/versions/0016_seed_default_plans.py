"""seed default plans

Revision ID: 0016_seed_default_plans
Revises: 0015_extend_users_for_billing
Create Date: 2024-05-02
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0016_seed_default_plans"
down_revision: str | None = "0015_extend_users_for_billing"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Insert Basic plan (500 credits, 50000 Toman, no AI features)
    op.execute(
        sa.text("""
            INSERT INTO plans (id, name, name_fa, tier, credits, price_toman, validity_period_days, features, is_active)
            VALUES (
                'pln_basic',
                'Basic',
                'پایه',
                'basic',
                500,
                50000,
                30,
                '{"ai_features_enabled": false, "requests_per_hour": 50, "concurrent_jobs": 2, "priority_processing": false}'::jsonb,
                true
            )
        """)
    )
    
    # Insert Pro plan (2000 credits, 150000 Toman, AI features enabled)
    op.execute(
        sa.text("""
            INSERT INTO plans (id, name, name_fa, tier, credits, price_toman, validity_period_days, features, is_active)
            VALUES (
                'pln_pro',
                'Pro',
                'حرفه‌ای',
                'pro',
                2000,
                150000,
                30,
                '{"ai_features_enabled": true, "requests_per_hour": 100, "concurrent_jobs": 5, "priority_processing": false}'::jsonb,
                true
            )
        """)
    )
    
    # Insert Enterprise plan (10000 credits, 600000 Toman, all features)
    op.execute(
        sa.text("""
            INSERT INTO plans (id, name, name_fa, tier, credits, price_toman, validity_period_days, features, is_active)
            VALUES (
                'pln_enterprise',
                'Enterprise',
                'سازمانی',
                'enterprise',
                10000,
                600000,
                30,
                '{"ai_features_enabled": true, "requests_per_hour": 500, "concurrent_jobs": 20, "priority_processing": true}'::jsonb,
                true
            )
        """)
    )


def downgrade() -> None:
    # Delete seeded plans in reverse order
    op.execute(sa.text("DELETE FROM plans WHERE id = 'pln_enterprise'"))
    op.execute(sa.text("DELETE FROM plans WHERE id = 'pln_pro'"))
    op.execute(sa.text("DELETE FROM plans WHERE id = 'pln_basic'"))
