"""Billing-local SQLAlchemy declarative base and metadata (Req 9.3).

The billing module owns its **own** ``MetaData`` / declarative base instead of
registering its tables on the app-wide ``sootak.platform.db.base.Base``. This is
what lets the module *carry its own schema*: the billing tables can be created,
migrated, and reset under a self-contained namespace (``BillingBase.metadata``)
that does not depend on any app internal.

Consequences of the isolation:

* ``models.py`` no longer imports ``sootak.platform.db.base`` — that was the
  single remaining app-internal import in the billing infrastructure layer
  (decoupling audit coupling point #4), so the module boundary is now clean.
* The billing tables reference the host's ``user_id`` (and, for legacy usage
  events, ``transcription_id``) as **opaque external identifiers**. No database
  ``ForeignKey`` to another module's tables is declared on this metadata, so
  ``BillingBase.metadata.create_all`` (and the module's own Alembic namespace in
  ``sootak/modules/billing/migrations``) is fully self-contained and can be
  applied to an empty database without the host's ``users``/``transcriptions``
  tables existing. A host project that *wants* referential integrity adds the
  foreign keys in its own migration layer (see ``docs/billing/reuse-guide.md``).
* The host app's Alembic history (``alembic/versions``) is unchanged and still
  owns the production billing tables, so ``alembic upgrade heads`` keeps working
  exactly as before — the module namespace is additive, not a replacement.
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase


class BillingBase(DeclarativeBase):
    """Declarative base for all billing ORM models.

    Owns a dedicated :class:`~sqlalchemy.MetaData` instance so billing schema is
    catalogued independently of the app-wide ``Base.metadata``.
    """

    metadata = MetaData()


# Convenience alias for callers/migrations that prefer the metadata directly.
BILLING_METADATA: MetaData = BillingBase.metadata
