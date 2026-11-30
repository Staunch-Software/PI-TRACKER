# ===========================================================================
# backend/app/services/vessel_owners.py
#
# Shared vessel -> (TSI, TA) in-charge mapping, originally local to
# api/routes/pending_items.py's _compute_pending_items. Factored out so other views that need the
# same "who owns this right now" concept (e.g. the SOA vendor detail modal's action-owner column)
# don't duplicate this list by hand — there is still no DB table for it (short, infrequently
# changed list, provided by the user 2026-11-15).
# ===========================================================================

# Vessel -> (TSI, TA) assignment, provided by the user 2026-11-15. A vessel not in this mapping
# has no known owner for either role.
VESSEL_OWNERS: dict[str, tuple[str, str]] = {
    "AMNSI MAXIMUS": ("Murtuza", "Sunil"),
    "AMNSI STALLION": ("Murtuza", "Sunil"),
    "GCL GANGA": ("Gaurav", "Jayasri"),
    "GCL TAPI": ("Murtuza", "Bharath"),
    "AM UMANG": ("Abhisek", "Gayathri"),
    "AMNS TUFMAX": ("Abhinav", "Viswa"),
    "AMNS POLAR": ("Abhinav", "Viswa"),
    "GCL SARASWATI": ("Abhinav", "Bharath"),
    "GCL FOS": ("Gaurav", "Bharath"),
    "GCL SABARMATI": ("Pavan", "Bharath"),
    "GCL YAMUNA": ("Gaurav", "Jayasri"),
    "GCL NARMADA": ("Pavan", "Viswa"),
    "AM KIRTI": ("Pavan", "Gayathri"),
    "AM TARANG": ("Pavan", "Sunil"),
}

# Exact-match against vessel_name.strip().upper() — the 4 AMNS-fleet vessels whose "Approved"
# SmartPAL invoices need the last_actioned_by check (see SmartpalInvoiceEntry.last_actioned_by
# docstring / pending_items.py's _compute_pending_items).
AMNS_VESSEL_NAMES_UPPER = {"AMNS POLAR", "AMNS TUFMAX", "AMNSI MAXIMUS", "AMNSI STALLION"}

# Display-only names for the internal 'TSI'/'TA' role keys.
ROLE_DISPLAY_NAMES = {"TSI": "Vessel Manager", "TA": "Purchaser"}


def owner(vessel_name: str | None, pending_side_role: str) -> tuple[str, str | None]:
    """pending_side_role is the role ('TSI' or 'TA') that owns the item while it's on the
    "pending" side of a stage; the other role owns it once that stage is approved. Returns
    (owner_role, owner_name) — owner_name is None for a vessel outside VESSEL_OWNERS."""
    tsi, ta = VESSEL_OWNERS.get((vessel_name or "").strip().upper(), (None, None))
    if pending_side_role == "TSI":
        return "TSI", tsi
    return "TA", ta
