"""add complaint_messages and complaint_templates tables

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-01
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS_ENUM = sa.Enum(
    "new",
    "in_progress",
    "resolved",
    name="complaintstatus",
    native_enum=False,
    length=20,
)

_DELIVERY_ENUM = sa.Enum(
    "sent",
    "blocked",
    "failed",
    name="complaintdeliverystatus",
    native_enum=False,
    length=20,
)

_DEFAULT_SEED = [
    (
        "new",
        "uz",
        "Murojaatingiz ro'yxatga olindi va mas'ul mutaxassislarga yo'naltirish uchun navbatga qo'yildi.",
    ),
    (
        "in_progress",
        "uz",
        "Murojaatingiz hozirda mutaxassislar tomonidan o'rganilmoqda.\nTekshiruv yakunlangach sizga qo'shimcha ma'lumot beramiz.",
    ),
    (
        "resolved",
        "uz",
        "Murojaatingiz ko'rib chiqildi va hal etildi.\nEkologik vaziyatni yaxshilashga qo'shgan hissangiz uchun rahmat!",
    ),
    (
        "new",
        "ru",
        "Ваше обращение зарегистрировано и поставлено в очередь на рассмотрение специалистам.",
    ),
    (
        "in_progress",
        "ru",
        "Ваше обращение сейчас рассматривается ответственными специалистами.\nПо итогам проверки мы сообщим вам результат.",
    ),
    (
        "resolved",
        "ru",
        "Ваше обращение рассмотрено и решено.\nСпасибо за вклад в улучшение экологической обстановки!",
    ),
    (
        "new",
        "en",
        "Your report has been registered and queued for review by our specialists.",
    ),
    (
        "in_progress",
        "en",
        "Your report is currently under review by our team.\nWe will update you once the inspection is complete.",
    ),
    (
        "resolved",
        "en",
        "Your report has been reviewed and resolved.\nThank you for helping improve air quality and the environment!",
    ),
]


def upgrade() -> None:
    op.create_table(
        "complaint_messages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("status", _STATUS_ENUM, nullable=False),
        sa.Column("language", sa.String(length=2), server_default="uz", nullable=False),
        sa.Column("message_text", sa.Text(), nullable=False),
        sa.Column("is_default_template", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("delivery_status", _DELIVERY_ENUM, server_default="sent", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_complaint_messages_complaint_id"), "complaint_messages", ["complaint_id"], unique=False)

    tpl_table = op.create_table(
        "complaint_templates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("status", _STATUS_ENUM, nullable=False),
        sa.Column("language", sa.String(length=2), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("status", "language", name="uq_complaint_template_status_lang"),
    )
    op.bulk_insert(
        tpl_table,
        [{"status": status, "language": lang, "body": body} for status, lang, body in _DEFAULT_SEED],
    )


def downgrade() -> None:
    op.drop_table("complaint_templates")
    op.drop_index(op.f("ix_complaint_messages_complaint_id"), table_name="complaint_messages")
    op.drop_table("complaint_messages")
