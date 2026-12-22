from fastapi import APIRouter

from app.api.routes import (
    approved_invoices,
    attachments,
    audit_log,
    auth,
    dashboard,
    dd_tracker,
    directory,
    import_export,
    invoice_registrations,
    landing_reports,
    owner_recipients,
    pd_tracker,
    pending_items,
    pi_entries,
    pir_entries,
    pir_rejections,
    soa_entries,
    table_layout,
    user_activity,
    users,
    vendor_attachments,
    vendor_mapping,
    vendor_orders,
    vendor_management,
    vendors,
    vessels,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(auth.router)
api_router.include_router(vessels.router)
api_router.include_router(vendors.router)
api_router.include_router(vendor_mapping.router)
api_router.include_router(owner_recipients.router)
api_router.include_router(pi_entries.router)
api_router.include_router(approved_invoices.router)
api_router.include_router(pir_entries.router)
api_router.include_router(pir_rejections.router)
api_router.include_router(invoice_registrations.router)
api_router.include_router(user_activity.router)
api_router.include_router(soa_entries.router)
api_router.include_router(landing_reports.router)
api_router.include_router(dd_tracker.router)
api_router.include_router(pd_tracker.router)
api_router.include_router(pending_items.router)
api_router.include_router(vendor_management.router)
api_router.include_router(vendor_attachments.router)
api_router.include_router(vendor_orders.router)
api_router.include_router(attachments.router)
api_router.include_router(audit_log.router)
api_router.include_router(import_export.router)
api_router.include_router(users.router)
api_router.include_router(dashboard.router)
api_router.include_router(table_layout.router)
api_router.include_router(directory.router)
