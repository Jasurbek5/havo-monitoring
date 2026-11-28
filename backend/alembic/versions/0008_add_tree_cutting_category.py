"""add tree_cutting to complaintcategory check constraint

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-28
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_ENUM = sa.Enum(
    "burning",
    "industrial",
    "smoke_dust",
    "transport",
    "other",
    name="complaintcategory",
    native_enum=False,
    length=20,
)

_NEW_ENUM = sa.Enum(
    "burning",
    "industrial",
    "smoke_dust",
    "transport",
    "tree_cutting",
    "other",
    name="complaintcategory",
    native_enum=False,
    length=20,
)


def _replace_pg_check(values: tuple[str, ...]) -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT conname, pg_get_constraintdef(oid) AS def "
            "FROM pg_constraint "
            "WHERE conrelid = 'complaints'::regclass AND contype = 'c'"
        )
    ).fetchall()
    for conname, condef in rows:
        if "category" in (condef or ""):
            op.drop_constraint(conname, "complaints", type_="check")
    allowed = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint(
        "complaintcategory",
        "complaints",
        f"category IN ({allowed})",
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("complaints") as batch_op:
            batch_op.alter_column(
                "category",
                existing_type=_OLD_ENUM,
                type_=_NEW_ENUM,
                existing_nullable=False,
            )
    else:
        _replace_pg_check(
            ("burning", "industrial", "smoke_dust", "transport", "tree_cutting", "other")
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("complaints") as batch_op:
            batch_op.alter_column(
                "category",
                existing_type=_NEW_ENUM,
                type_=_OLD_ENUM,
                existing_nullable=False,
            )
    else:
        _replace_pg_check(
            ("burning", "industrial", "smoke_dust", "transport", "other")
        )
