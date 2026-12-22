from collections.abc import Callable
from datetime import datetime, timezone
import uuid

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.enums import UserRole
from app.core.security import SESSION_COOKIE_NAME, read_session_token
from app.db.session import get_db
from app.models.user import User
from app.models.user_session import UserSession


def get_current_user(
    db: Session = Depends(get_db),
    pi_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> User:
    if not pi_session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    parsed = read_session_token(pi_session)
    if not parsed:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid")

    user_id, token_version, session_id = parsed
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid") from exc

    user = db.get(User, user_id)
    if not user or not user.is_active or user.token_version != token_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid")

    session_row = db.get(UserSession, session_uuid)
    now = datetime.now(timezone.utc)
    if (
        not session_row
        or session_row.user_id != user.id
        or session_row.revoked_at is not None
        or session_row.expires_at <= now
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid")

    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    def dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
        return current_user

    return dependency


# Hardcoded allowlist, not a role/module flag — the "User Activity" (Registered by / Rejected by)
# feature surfaces per-person productivity data scraped from SmartPAL and is deliberately
# restricted to these two people regardless of their app role, rather than gated by ADMIN/EDITOR
# like everything else in this file. Lowercased for a case-insensitive match against User.email
# (CITEXT in the DB already, but this dependency doesn't touch the DB for the comparison).
USER_ACTIVITY_ALLOWED_EMAILS = {"techdevops@ozellar.com", "karunya.pius@ozellar.com"}


def require_user_activity_access(current_user: User = Depends(get_current_user)) -> User:
    if current_user.email.lower() not in USER_ACTIVITY_ALLOWED_EMAILS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view this data")
    return current_user


def require_module_access(module: str) -> Callable[[User], User]:
    """Gates a module's routes on the per-user can_access_pi/can_access_pir flags (independent
    of role) — ADMIN always passes regardless of the flags, same stance the frontend takes (see
    useRole.ts / TopNav.tsx), so an admin can never lock themselves out by unchecking their own
    boxes. module must be 'pi' or 'pir'."""
    flag_attr = {
        "pi": "can_access_pi",
        "pir": "can_access_pir",
        "soa": "can_access_soa",
        "landing": "can_access_landing",
        "dd": "can_access_dd",
        "vendor": "can_access_vendor",
        "pd": "can_access_pd",
        "vendor_orders": "can_access_vendor_orders",
        "pending_items": "can_access_pending_items",
    }[module]

    def dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role != UserRole.ADMIN and not getattr(current_user, flag_attr):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"You don't have access to the {module.upper()} module",
            )
        return current_user

    return dependency
