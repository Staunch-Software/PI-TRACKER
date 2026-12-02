# ===========================================================================
# backend/app/services/vessel_owners.py
#
# Shared vessel -> (TSI, TA) in-charge lookup backed by the `vessels` and
# `users` tables (`vessels.assigned_tsi_id` and `vessels.assigned_ta_id`),
# configured via the Admin Vessels UI. Used by Pending Items and SOA action-owner
# enrichment so both views always agree on who owns each vessel's items.
# ===========================================================================
from dataclasses import dataclass

from sqlalchemy.orm import Session, joinedload

from app.models.vessel import Vessel

# Exact-match against vessel_name.strip().upper() — the 4 AMNS-fleet vessels whose "Approved"
# SmartPAL invoices need the last_actioned_by check (see SmartpalInvoiceEntry.last_actioned_by
# docstring / pending_items.py's _compute_pending_items).
AMNS_VESSEL_NAMES_UPPER = {"AMNS POLAR", "AMNS TUFMAX", "AMNSI MAXIMUS", "AMNSI STALLION"}

# Display-only names for the internal 'TSI'/'TA' role keys.
ROLE_DISPLAY_NAMES = {"TSI": "Vessel Manager", "TA": "Purchaser"}


@dataclass(frozen=True)
class VesselOwnerInfo:
    tsi_name: str | None
    ta_name: str | None
    tsi_email: str | None
    ta_email: str | None


def load_vessel_owners(db: Session) -> dict[str, VesselOwnerInfo]:
    """Load canonical UPPER vessel_name -> VesselOwnerInfo from the DB."""
    vessels = (
        db.query(Vessel)
        .options(joinedload(Vessel.assigned_tsi), joinedload(Vessel.assigned_ta))
        .all()
    )
    owners: dict[str, VesselOwnerInfo] = {}
    for vessel in vessels:
        canon = (vessel.name or "").strip().upper()
        if not canon:
            continue
        tsi = vessel.assigned_tsi
        ta = vessel.assigned_ta
        tsi_name = tsi.full_name.strip() if tsi and tsi.full_name and tsi.full_name.strip() else None
        ta_name = ta.full_name.strip() if ta and ta.full_name and ta.full_name.strip() else None
        tsi_email = tsi.email.strip() if tsi and tsi.email and tsi.email.strip() else None
        ta_email = ta.email.strip() if ta and ta.email and ta.email.strip() else None
        if tsi_name or ta_name:
            owners[canon] = VesselOwnerInfo(
                tsi_name=tsi_name,
                ta_name=ta_name,
                tsi_email=tsi_email,
                ta_email=ta_email,
            )
    return owners


def owner_from_map(
    owners_map: dict[str, VesselOwnerInfo],
    vessel_name: str | None,
    pending_side_role: str,
) -> tuple[str, str | None]:
    """pending_side_role is the role ('TSI' or 'TA') that owns the item while it's on the
    "pending" side of a stage; the other role owns it once that stage is approved. Returns
    (owner_role, owner_name) — owner_name is None for a vessel without an assigned owner."""
    info = owners_map.get((vessel_name or "").strip().upper())
    if pending_side_role == "TSI":
        return "TSI", info.tsi_name if info else None
    return "TA", info.ta_name if info else None


def matches_actor(
    user_full_name: str | None,
    user_email: str | None,
    last_actioned_by: str | None,
) -> bool:
    """Match a SmartPAL last_actioned_by string against an assigned user's full_name/email.

    Handles short vs full names (e.g. 'Viswa' vs 'Viswanathan Narayanan', 'Bharath' vs 'Bharat N')
    without false positives across shared surnames (e.g. 'Jayasri Viswanathan').
    """
    if not last_actioned_by:
        return False
    actor = last_actioned_by.strip().lower()
    if not actor:
        return False
    if user_full_name:
        fn = user_full_name.strip().lower()
        if fn and fn in actor:
            return True
        parts = fn.split()
        first = parts[0] if parts else ""
        if len(first) >= 3 and (first in actor or (len(actor) >= 4 and first.startswith(actor))):
            return True
    if user_email:
        local = user_email.strip().lower().split("@")[0].split(".")[0]
        if len(local) >= 3 and local in actor:
            return True
    return False
