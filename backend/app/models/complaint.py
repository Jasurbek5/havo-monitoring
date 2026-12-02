import enum
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy import false as sa_false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, str_enum
from app.models.district import District
from app.models.user import User


class ComplaintCategory(enum.StrEnum):
    BURNING = "burning"  # chiqindi / o't yoqish
    INDUSTRIAL = "industrial"  # sanoat chiqindisi
    SMOKE_DUST = "smoke_dust"  # tutun / chang
    TRANSPORT = "transport"
    TREE_CUTTING = "tree_cutting"  # daraxtlarni noqonuniy kesish
    OTHER = "other"


class ComplaintStatus(enum.StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"


class ComplaintDeliveryStatus(enum.StrEnum):
    SENT = "sent"
    BLOCKED = "blocked"
    FAILED = "failed"


class Complaint(CreatedAtMixin, Base):
    __tablename__ = "complaints"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Koordinatadan aniqlangan eng yaqin hudud (dashboard filtri uchun)
    district_id: Mapped[int | None] = mapped_column(
        ForeignKey("districts.id", ondelete="SET NULL"), index=True
    )
    category: Mapped[ComplaintCategory] = mapped_column(str_enum(ComplaintCategory))
    status: Mapped[ComplaintStatus] = mapped_column(
        str_enum(ComplaintStatus), default=ComplaintStatus.NEW, index=True
    )
    lat: Mapped[float]
    lon: Mapped[float]
    # True bo'lsa foydalanuvchi aniq nuqta yubormagan, hudud markazi olingan.
    location_is_approx: Mapped[bool] = mapped_column(default=False, server_default=sa_false())
    text: Mapped[str] = mapped_column(Text)
    # Telegram file_id va serverga yuklab olingan nusxa yo'li (dashboard shuni ko'rsatadi)
    photo_file_id: Mapped[str | None] = mapped_column(String(255))
    photo_path: Mapped[str | None] = mapped_column(String(255))
    admin_note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped[User | None] = relationship(lazy="joined")
    district: Mapped[District | None] = relationship(lazy="joined")
    messages: Mapped[list["ComplaintMessage"]] = relationship(
        "ComplaintMessage",
        back_populates="complaint",
        cascade="all, delete-orphan",
        order_by="ComplaintMessage.id.asc()",
        lazy="selectin",
    )


class ComplaintMessage(CreatedAtMixin, Base):
    """Murojaat bo'yicha foydalanuvchiga yuborilgan har bir javob/xabar tarixi."""

    __tablename__ = "complaint_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    complaint_id: Mapped[int] = mapped_column(
        ForeignKey("complaints.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[ComplaintStatus] = mapped_column(str_enum(ComplaintStatus))
    language: Mapped[str] = mapped_column(String(2), default="uz", server_default="uz")
    message_text: Mapped[str] = mapped_column(Text)
    is_default_template: Mapped[bool] = mapped_column(default=False, server_default=sa_false())
    delivery_status: Mapped[ComplaintDeliveryStatus] = mapped_column(
        str_enum(ComplaintDeliveryStatus),
        default=ComplaintDeliveryStatus.SENT,
        server_default=ComplaintDeliveryStatus.SENT.value,
    )

    complaint: Mapped[Complaint] = relationship(back_populates="messages")


class ComplaintTemplate(Base):
    """Admin tomonidan tahrirlanadigan holat/til kesimidagi default javob shablonlari."""

    __tablename__ = "complaint_templates"
    __table_args__ = (
        UniqueConstraint("status", "language", name="uq_complaint_template_status_lang"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[ComplaintStatus] = mapped_column(str_enum(ComplaintStatus))
    language: Mapped[str] = mapped_column(String(2))
    body: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
