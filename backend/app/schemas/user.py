import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr

from app.core.enums import UserRole
from app.schemas.base import CamelModel


class UserOut(CamelModel):
    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: UserRole
    rank: str | None = None
    is_active: bool
    can_access_pi: bool
    can_access_pir: bool
    can_access_soa: bool
    can_access_landing: bool
    can_access_dd: bool
    can_access_vendor: bool
    can_access_pd: bool
    can_access_vendor_orders: bool
    can_access_pending_items: bool
    created_at: datetime


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ChangePasswordRequest(CamelModel):
    current_password: str
    new_password: str
