# ===========================================================================
# backend/app/api/routes/directory.py
#
# Backs the mail-sending modals' To/CC recipient autocomplete (confirmed with the user
# 2026-12-01) — "type 2-4 letters, matching tenant mail users show up", same as Outlook's own
# people-picker. Proxies MsGraphClient.search_users so the frontend never holds the app-only
# Graph token (same client-credentials auth the SOA mailbox ingestion already uses — see that
# module's docstring).
# ===========================================================================
import logging

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.directory import DirectoryUserOut
from app.services.soa_scraper.ms_graph_client import MsGraphClient

log = logging.getLogger(__name__)

router = APIRouter(prefix="/directory", tags=["directory"])


@router.get("/users/search", response_model=list[DirectoryUserOut])
def search_directory_users(
    q: str = Query(min_length=2, max_length=100),
    _: User = Depends(get_current_user),
) -> list[DirectoryUserOut]:
    """Needs the `User.Read.All` (or `User.ReadBasic.All`) APPLICATION permission added +
    tenant-admin-consented on the same Azure AD app registration Mail.Read already uses — NOT
    granted as of 2026-12-01 (see MsGraphClient.search_users docstring). Deliberately returns []
    on any failure (missing permission, Graph outage, misconfigured credentials) rather than
    erroring out the whole modal — the recipient picker just falls back to typing the email
    manually, the pre-existing behavior, instead of blocking mail sending on Graph being set up."""
    try:
        client = MsGraphClient()
        users = client.search_users(q)
    except Exception as e:
        log.warning(f"[DIRECTORY] User search failed for query={q!r}: {e}")
        return []
    return [
        DirectoryUserOut(
            display_name=u.get("displayName"),
            mail=u.get("mail"),
            user_principal_name=u.get("userPrincipalName"),
            job_title=u.get("jobTitle"),
        )
        for u in users
        if u.get("mail")
    ]
