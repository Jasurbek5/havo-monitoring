"""Barcha modellar shu yerda import qilinadi, shunda Alembic ularni ko'radi."""

from app.models.admin import AdminUser
from app.models.air_quality import AirQualityLog
from app.models.base import Base
from app.models.complaint import (
    Complaint,
    ComplaintCategory,
    ComplaintDeliveryStatus,
    ComplaintMessage,
    ComplaintStatus,
    ComplaintTemplate,
)
from app.models.district import District, DistrictKind
from app.models.user import User
from app.models.user_location import UserLocation

__all__ = [
    "AdminUser",
    "AirQualityLog",
    "Base",
    "Complaint",
    "ComplaintCategory",
    "ComplaintDeliveryStatus",
    "ComplaintMessage",
    "ComplaintStatus",
    "ComplaintTemplate",
    "District",
    "DistrictKind",
    "User",
    "UserLocation",
]
