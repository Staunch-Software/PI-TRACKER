import { AuditAction, AuditEntityType, Currency, Department, FollowUpStatus, OilType, SoaMatchSource, UserRole } from './enums';

export interface User {
  id: string;
  email: string;
  fullName: string;
  role: UserRole;
  rank?: 'TSI' | 'TA' | string | null;
  isActive: boolean;
  // Per-user module access, independent of role — ADMIN always has full access regardless of
  // these (see useRole.ts / backend/app/api/deps.py require_module_access).
  canAccessPi: boolean;
  canAccessPir: boolean;
  canAccessSoa: boolean;
  canAccessLanding: boolean;
  canAccessDd: boolean;
  canAccessVendor: boolean;
  canAccessPd: boolean;
  canAccessVendorOrders: boolean;
  canAccessPendingItems: boolean;
  createdAt: string;
}

export interface Vessel {
  id: string;
  name: string;
  imoNumber: string | null;
  isActive: boolean;
  // Assigned TSI (Vessel Manager) & TA (Purchaser) users — drive Pending Items, SOA action-owner,
  // and vessel-review emails; assignedTaId also supplies the "from" mailbox for PI reminders.
  assignedTsiId: string | null;
  assignedTsiName: string | null;
  assignedTsiEmail: string | null;
  assignedTaId: string | null;
  assignedTaName: string | null;
  assignedTaEmail: string | null;
}

export interface Vendor {
  id: string;
  name: string;
  email: string | null;
  isActive: boolean;
}

// Admin-managed list of emails that receive the "send owner reminder" (red button) — one flat
// list shared across all vessels, not per-vessel.
export interface OwnerRecipient {
  id: string;
  name: string | null;
  email: string;
  isActive: boolean;
  createdAt: string;
}

// Mirrors all 23 columns of the "Follow-up Tracker" sheet, plus computed/audit fields.
export interface PiEntry {
  id: string;
  seqNo: number; // S.No.
  dprNo: string | null; // DPR No. — null until assigned (see "Add New PI")
  dprDate: string | null;
  vesselId: string;
  vesselName: string; // joined for display
  vendorId: string;
  vendorName: string; // joined for display
  serviceDetails: string | null;
  amountInr: number | null;
  fcAmount: number | null;
  currency: Currency;
  paymentDate: string | null;
  paymentReference: string | null;
  daysSincePayment: number | null; // computed at query time, never stored
  // Wire field is "followupStatus" (no capital U) — Pydantic's to_camel on the backend's
  // followup_status produces this, since "followup" is one word, not "follow_up".
  followupStatus: FollowUpStatus;
  lastKnownRemark: string | null;
  reminder1SentDate: string | null;
  reminder2SentDate: string | null;
  finalInvoiceReceived: boolean;
  poNumber: string | null;
  piNumber: string | null;
  piSentDate: string | null;
  invoiceNo: string | null;
  invoiceDate: string | null;
  invoiceFileName: string | null;
  attachedBy: string | null; // user id
  attachedByName: string | null; // joined for display
  dateAttached: string | null;
  notes: string | null;
  createdBy: string;
  createdAt: string;
  updatedBy: string | null;
  updatedAt: string;
  attachmentCount: number;
}

export interface InvoiceAttachment {
  id: string;
  piEntryId: string;
  fileName: string;
  contentType: string;
  sizeBytes: number;
  uploadedBy: string;
  uploadedByName: string;
  uploadedAt: string;
  downloadUrl: string;
}

export interface AuditLogEntry {
  id: number;
  entityType: AuditEntityType;
  entityId: string;
  action: AuditAction;
  changedBy: string | null;
  changedByName: string | null;
  changes: Record<string, { old: unknown; new: unknown }> | null;
  summary: string | null; // human-readable one-liner for the feed
  createdAt: string;
  isRead: boolean; // per-user: whether the current user has marked this read
  vesselId: string | null;
  vesselName: string | null;
}

export interface DashboardKpis {
  total: number;
  received: number;
  notFollowedUp: number;
  reminderSent: number;
  internalCheck: number;
  discrepancy: number;
  scheduled: number;
  other: number;
  notApplicable: number;
  overdue30Plus: number;
}

export interface OverdueEntry {
  id: string;
  dprNo: string | null;
  vesselName: string;
  vendorName: string;
  amountInr: number | string | null;
  currency: Currency;
  daysSincePayment: number;
  followupStatus: FollowUpStatus;
}

export interface PaginatedResult<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

// TSI/TA Pending Items report: mirrors PendingItemOut/PendingItemsFilterOptions in
// backend/app/schemas/pending_items.py.
export interface PendingItem {
  stage: string;
  referenceNo: string | null;
  title: string | null;
  vesselName: string | null;
  vendor: string | null;
  status: string | null;
  ownerRole: string;
  ownerName: string | null;
  ageingDays: number | null;
  referenceDate: string | null;
  priority?: string | null;
  critical?: boolean | null;
  department?: string | null;
  reqCategory?: string | null;
  disputedBy?: string | null;
  disputedAt?: string | null;
  disputedRemarks?: string | null;
  vendorInvoiceNo?: string | null;
  poAmount?: number | string | null;
  poCurrency?: string | null;
  invoicePresent?: boolean | null;
  invoiceCount?: number | null;
  invoiceAmount?: number | string | null;
  invoiceCurrency?: string | null;
  amountDifference?: number | string | null;
}

export interface PendingItemsFilterOptions {
  vesselName: string[];
  stage: string[];
  ownerName: string[];
  status: string[];
}

export interface PendingItemsCountEntry {
  stage: string;
  ownerRole: string;
  count: number;
}

export interface PendingVesselCount {
  vesselName: string;
  count: number;
}

export interface PendingOwnerBreakdown {
  ownerName: string;
  ownerRole: 'TSI' | 'TA';
  totalCount: number;
  vessels: PendingVesselCount[];
}

export interface PendingStageBreakdown {
  stage: string;
  total: number;
  tsiTotal: number;
  taTotal: number;
  owners: PendingOwnerBreakdown[];
}

export interface PendingDashboardVesselRow {
  vesselName: string;
  requisitionCount: number;
  poCount: number;
  invoiceCount: number;
  totalCount: number;
  weeklyTrend?: (number | null)[];
  weeklyTrendStatuses?: ('increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string)[];
  trendDiff?: number;
  trendStatus?: 'increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string;
}

export interface PendingDashboardOwnerGroup {
  ownerName: string;
  ownerRole: 'TSI' | 'TA';
  requisitionTotal: number;
  poTotal: number;
  invoiceTotal: number;
  totalCount: number;
  vessels: PendingDashboardVesselRow[];
  weeklyTrend?: (number | null)[];
  weeklyTrendStatuses?: ('increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string)[];
  trendDiff?: number;
  trendStatus?: 'increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string;
}

export interface PendingDashboardTotals {
  requisitionTotal: number;
  poTotal: number;
  invoiceTotal: number;
  grandTotal: number;
  weeklyTrend?: (number | null)[];
  weeklyTrendStatuses?: ('increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string)[];
  trendDiff?: number;
  trendStatus?: 'increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string;
}

export interface PendingDashboardSummaryResponse {
  tsiGroups: PendingDashboardOwnerGroup[];
  taGroups: PendingDashboardOwnerGroup[];
  tsiTotals: PendingDashboardTotals;
  taTotals: PendingDashboardTotals;
  fleetTotals: PendingDashboardTotals;
  weekLabels?: string[];
}

export interface PendingStageSummaryVesselRow {
  vesselName: string;
  above90Count: number;
  between3090Count: number;
  below30Count: number;
  totalCount: number;
  weeklyTrend?: (number | null)[];
  weeklyTrendStatuses?: ('increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string)[];
  trendDiff?: number;
  trendStatus?: 'increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string;
}

export interface PendingStageSummaryOwnerGroup {
  ownerName: string;
  ownerRole: 'TSI' | 'TA';
  above90Total: number;
  between3090Total: number;
  below30Total: number;
  totalCount: number;
  vessels: PendingStageSummaryVesselRow[];
  weeklyTrend?: (number | null)[];
  weeklyTrendStatuses?: ('increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string)[];
  trendDiff?: number;
  trendStatus?: 'increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string;
}

export interface PendingStageSummaryTotals {
  above90Total: number;
  between3090Total: number;
  below30Total: number;
  grandTotal: number;
  weeklyTrend?: (number | null)[];
  weeklyTrendStatuses?: ('increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string)[];
  trendDiff?: number;
  trendStatus?: 'increased_red' | 'increased_amber' | 'reduced_green' | 'neutral' | string;
}

export interface PendingStageSummaryResponse {
  stage: string;
  subFilter: 'all' | 'critical' | 'ageing_90' | string;
  tsiGroups: PendingStageSummaryOwnerGroup[];
  taGroups: PendingStageSummaryOwnerGroup[];
  tsiTotals: PendingStageSummaryTotals;
  taTotals: PendingStageSummaryTotals;
  fleetTotals: PendingStageSummaryTotals;
  weekLabels?: string[];
}

// Vendor Payment tab: mirrors VendorPaymentSummaryResponse in backend/app/schemas/pending_items.py.
export interface VendorPaymentCurrencyTotal {
  currency: string;
  paidAmount: number | string;
  unpaidAmount: number | string;
  totalAmount: number | string;
}

export interface VendorPaymentVendorRow {
  vendorName: string;
  invoiceCount: number;
  paidInvoiceCount: number;
  unpaidInvoiceCount: number;
  currencyTotals: VendorPaymentCurrencyTotal[];
  primaryCurrency: string | null;
  paidPercent: number | null;
  vendorDetailsMissingFields: string[];
  vendorDetailsAllFields: string[];
  paidUsd?: number | string | null;
  unpaidUsd?: number | string | null;
  totalUsd?: number | string | null;
  usdMissingCurrencies?: string[];
}

export interface VendorPaymentFleetTotals {
  vendorCount: number;
  invoiceCount: number;
  paidInvoiceCount?: number;
  unpaidInvoiceCount?: number;
  currencyTotals: VendorPaymentCurrencyTotal[];
  paidUsd?: number | string | null;
  unpaidUsd?: number | string | null;
  totalUsd?: number | string | null;
  usdMissingCurrencies?: string[];
}

export interface VendorPaymentSummaryResponse {
  fleet: 'amns' | 'other';
  vendors: VendorPaymentVendorRow[];
  totals: VendorPaymentFleetTotals;
  fxRatesAsOf?: string | null;
}

export interface SendPendingSummaryEmailRequest {
  role?: string;
  stage?: string | null;
  critical?: boolean | null;
  ageing90?: boolean | null;
  testEmail?: string | null;
  subject?: string | null;
  body?: string | null;
  toEmails?: string[] | null;
  ccEmails?: string[] | null;
}

export interface SendPendingSummaryEmailResponse {
  sent: boolean;
  role: string;
  stage: string | null;
  recipients: string[];
  ccRecipients: string[];
  subject: string;
  fromMailbox: string;
  attachmentFilename: string;
  attachmentFilenames?: string[];
  itemsCount: number;
}

export interface PreviewPendingSummaryEmailResponse {
  role: string;
  stage: string | null;
  subject: string;
  body?: string;
  fromMailbox: string;
  defaultToEmails: string[];
  defaultCcEmails: string[];
  attachmentFilename: string;
  attachmentFilenames?: string[];
  itemsCount: number;
  htmlBody: string;
}

export interface InvoiceDisputeMailPreviewResponse {
  invoiceNo: string;
  vesselName: string | null;
  vendorName: string | null;
  subject: string;
  body: string;
  defaultToEmails: string[];
  vendorEmailFound: boolean;
  fromMailbox: string;
}

export interface SendInvoiceDisputeMailResponse {
  sent: boolean;
  recipients: string[];
  ccRecipients: string[];
  subject: string;
  fromMailbox: string;
}

export interface VesselPrReviewEmailRequest {
  vesselName: string;
  prType?: 'all' | 'critical' | 'ageing_90';
  role?: 'ALL' | 'TSI' | 'TA';
  subject?: string | null;
  body?: string | null;
  toEmails?: string[] | null;
  ccEmails?: string[] | null;
  testEmail?: string | null;
}

export interface PreviewVesselPrReviewEmailResponse {
  vesselName: string;
  prType: string;
  subject: string;
  body?: string;
  fromMailbox: string;
  defaultToEmails: string[];
  defaultCcEmails: string[];
  itemsCount: number;
  items: PendingItem[];
  htmlBody: string;
  attachmentFilename: string;
}

export interface SendVesselPrReviewEmailResponse {
  sent: boolean;
  vesselName: string;
  prType: string;
  recipients: string[];
  ccRecipients: string[];
  subject: string;
  fromMailbox: string;
  attachmentFilename: string;
  itemsCount: number;
}

// Import wizard: mirrors ImportRowData in backend/app/schemas/import_wizard.py.
export interface ImportRowData {
  rowNumber: number;
  dprNo: string | null;
  dprDate: string | null;
  vesselName: string | null;
  vendorName: string | null;
  serviceDetails: string | null;
  amountInr: number | string | null;
  fcAmount: number | string | null;
  currency: Currency;
  paymentDate: string | null;
  paymentReference: string | null;
  followupStatus: FollowUpStatus;
  lastKnownRemark: string | null;
  reminder1SentDate: string | null;
  reminder2SentDate: string | null;
  finalInvoiceReceived: boolean;
  piNumber: string | null;
  piSentDate: string | null;
  invoiceNo: string | null;
  invoiceDate: string | null;
  notes: string | null;
}

export interface ImportRowPreview extends ImportRowData {
  errors: string[];
  isDuplicate: boolean;
  existingId: string | null;
  vesselExists: boolean;
  vendorExists: boolean;
}

export interface ImportParseResponse {
  rows: ImportRowPreview[];
  totalRows: number;
  validRows: number;
  errorRows: number;
  duplicateRows: number;
}

export type ImportDecision = 'insert' | 'update' | 'skip';

export interface ImportCommitResponse {
  inserted: number;
  updated: number;
  skipped: number;
  failed: number;
  errors: string[];
}

// ── Vendor Mapping (admin) ────────────────────────────────────────────────────────

export interface VendorMapping {
  id: string;
  vendorName: string;
  department: Department;
  active: boolean;
  createdAt: string;
  updatedAt: string;
}

// Vendor mapping health check — mirrors backend/app/schemas/vendor_department_mapping.py.
export interface VendorMappingHealthCandidate {
  vendorName: string;
  invoiceCount: number;
}

export interface VendorMappingHealthIssue {
  mappingId: string;
  vendorName: string;
  department: Department;
  candidates: VendorMappingHealthCandidate[];
}

export interface VendorMappingHealthCheck {
  totalActiveMappings: number;
  unmatchedCount: number;
  issues: VendorMappingHealthIssue[];
}

// Vendor mapping import wizard: mirrors backend/app/schemas/vendor_department_mapping.py.
export interface ColumnMappingCandidate {
  rawHeader: string;
  columnIndex: number;
  guessedField: 'vendor_name' | 'department' | null;
}

export interface VendorImportRowPreview {
  rowNumber: number;
  vendorName: string | null;
  department: Department | null;
  errors: string[];
  isUpdate: boolean;
}

export interface VendorImportParseResponse {
  needsMapping: boolean;
  headers: ColumnMappingCandidate[];
  rows: VendorImportRowPreview[];
  totalRows: number;
  validRows: number;
  errorRows: number;
}

export interface VendorImportRejectedRow {
  rowNumber: number;
  reason: string;
}

export interface VendorImportCommitResponse {
  inserted: number;
  updated: number;
  rejected: VendorImportRejectedRow[];
}

// ── PIR (Problematic Invoice Resolution) ────────────────────────────────────────

export type PirDepartment = 'TECHNICAL' | 'MANNING' | 'UNCLASSIFIED';

// Mirrors backend/app/schemas/pir_entry.py PirEntryOut.
export interface PirEntry {
  id: string;
  smartpalInvoiceId: number;
  documentId: number | null;
  invoiceNo: string | null;
  regInvoiceNo: string | null;
  vendorInvoiceNo: string | null;
  vendorName: string | null;
  vesselName: string | null;
  companyName: string | null;
  vendorBankName: string | null;
  vendorAccountCode: string | null;
  vendorSwiftCode: string | null;
  regDate: string | null;
  frwdFrom: string | null;
  amount: number | string | null;
  status: string | null;
  poNos: string | null;
  currencyCode: string | null;
  totalDatapoints: number | null;
  availableDataPoints: number | null;
  modifiedFromPal: boolean | null;
  rejectRemark: string | null;
  department: PirDepartment;
  // Canonical vessels-table name this row matches, or "No vessel assigned" / "Not in Fleet" —
  // see backend/app/services/pir_vessel_matcher.py. Group by this, not vesselName, so naming
  // variants ("AMNS Polar" vs "POLAR") land in the same group. A manual assignment (see
  // assignedVesselId) always wins over the automatic match.
  vesselGroup: string;
  assignedVesselId: string | null;
  // (CURRENT_DATE - regDate), computed server-side — null when regDate itself is null.
  ageDays: number | null;
  firstScrapedAt: string;
  lastScrapedAt: string;
  // Set once this invoice disappears from a live SmartPAL sweep (resolved/pushed to normal
  // invoice processing) — null while still open.
  resolvedAt: string | null;
}

export interface PirDepartmentCounts {
  all: number;
  technical: number;
  manning: number;
  unclassified: number;
}

// Mirrors backend/app/schemas/pir_entry.py PirKpisOut.
export interface PirOldestInvoice {
  id: string;
  invoiceNo: string | null;
  vendorName: string | null;
  vesselGroup: string;
  ageDays: number;
}

export interface PirCurrencyMixEntry {
  currencyCode: string;
  count: number;
  percentage: number;
}

export interface PirKpis {
  totalOpen: number;
  byDepartment: PirDepartmentCounts;
  needsTriageCount: number;
  oldestInvoice: PirOldestInvoice | null;
  currencyMix: PirCurrencyMixEntry[];
}

// Mirrors backend/app/schemas/invoice_registration.py InvoiceRegistrationSummaryEntry.
export interface InvoiceRegistrationSummaryEntry {
  registeredBy: string;
  count: number;
}

// Mirrors backend/app/schemas/invoice_registration.py InvoiceRegistrationDailyEntry.
export interface InvoiceRegistrationDailyEntry {
  date: string;
  registeredBy: string;
  count: number;
}

// Mirrors backend/app/schemas/pir_rejection.py PirRejectionSummaryEntry.
export interface PirRejectionSummaryEntry {
  rejectedBy: string;
  count: number;
}

// Mirrors backend/app/schemas/pir_rejection.py PirRejectionDailyEntry.
export interface PirRejectionDailyEntry {
  date: string;
  rejectedBy: string;
  count: number;
}

// ── SOA (Statement of Account reconciliation) ───────────────────────────────────

// Mirrors backend/app/schemas/soa_entry.py SoaLineItemOut.
export interface SoaLineItem {
  id: string;
  soaDocumentId: string;

  invoiceNumber: string;
  invoiceDate: string | null;
  amount: number | string | null;
  remainingAmount: number | string | null;
  currency: string | null;

  vesselNameRaw: string | null;
  vesselId: string | null;
  vesselName: string | null;

  matchSource: SoaMatchSource;
  matchStatusLabel: string | null;
  matchedEntryId: string | null;
  matchedAt: string | null;

  // Who needs to act next right now (or who disputed it) — see backend's _attach_action_details.
  // 'PIR' always carries actionOwnerName 'Preeti'. Null whenever the match isn't SmartPAL/PIR, or
  // a SmartPAL match's vessel has no known TSI/TA in-charge.
  actionOwnerRole: 'TSI' | 'TA' | 'PIR' | 'DISPUTED' | 'AMNS_INTERNAL' | 'COMPLETED' | null;
  actionOwnerName: string | null;
  disputedBy: string | null;
  disputedAt: string | null;
  disputedRemarks: string | null;

  vendorNameRaw: string | null;
  senderEmail: string;
  senderDomain: string;
  // The vendor-identity key resolved through domain aliases (e.g. Navarino's navarino.gr/
  // navarino.com.cy) — group by this, not senderDomain, so aliased vendors land in one group.
  canonicalDomain: string;
  hasAttachment: boolean;
  soaSubject: string | null;
  soaReceivedAt: string;

  createdAt: string;
}

export interface SoaMatchSourceCounts {
  smartpal: number;
  pir: number;
  invoiceMail: number;
  localInvoice: number;
  none: number;
}

export interface SoaKpis {
  totalLineItems: number;
  totalVendors: number;
  byMatchSource: SoaMatchSourceCounts;
  needsTriageCount: number;
  totalOutstandingByCurrency: Record<string, number | string>;
}

export interface SoaRematchResult {
  matchedCount: number;
}

// Mirrors backend/app/schemas/soa_entry.py PaymentStatusRow/PaymentStatusCheckResult — the daily
// SAP "Payment Status" export (already-paid invoices) checked against our own records. A one-off
// report, not a tracked document: nothing here is persisted.
export interface PaymentStatusRow {
  docRef: string;
  vendorName: string | null;
  amount: number | string | null;
  currency: string | null;
  docDate: string | null;
  found: boolean;
  matchSource: string;
  matchStatusLabel: string | null;
}

export interface PaymentStatusCheckResult {
  rows: PaymentStatusRow[];
  totalRows: number;
  foundCount: number;
  notFoundCount: number;
}

// Mirrors backend/app/schemas/soa_entry.py SoaVendorMailPreview/SoaVendorMailSendResult — the
// "download/mail this vendor's current line items" flow off SoaVendorDetailModal.
export interface SoaVendorMailPreview {
  vendorLabel: string;
  subject: string;
  body?: string;
  fromMailbox: string;
  defaultToEmails: string[];
  defaultCcEmails: string[];
  attachmentFilename: string;
  itemsCount: number;
  htmlBody: string;
}

export interface SoaVendorMailSendResult {
  sent: boolean;
  recipients: string[];
  ccRecipients: string[];
  subject: string;
  fromMailbox: string;
  attachmentFilename: string;
  itemsCount: number;
}

// ── Landing Reports ──────────────────────────────────────────────────────────────

// Mirrors backend/app/schemas/landing_report.py LandingReportOut.
export interface LandingReport {
  id: string;
  seqNo: number;
  vesselId: string;
  vesselName: string;
  port: string | null;
  oilType: OilType;
  offlandedDate: string | null;
  shipmentStatus: string | null;
  reportStatus: string | null;
  createdAt: string;
  updatedAt: string;
}

// Request body for create/edit — seqNo is system-generated and never sent.
export interface LandingReportInput {
  vesselId: string;
  port: string | null;
  oilType: OilType;
  offlandedDate: string | null;
  shipmentStatus: string | null;
  reportStatus: string | null;
}

// ── DD Tracker ───────────────────────────────────────────────────────────────────

// Mirrors backend/app/schemas/dd_tracker.py DdTrackerEntryOut. Manual fields are team-entered;
// pr*/po* fields are live-joined from pr_entries/po_entries at read time (see
// backend/app/api/routes/dd_tracker.py) — null when the linked requisitionNo/poNo has no match.
export interface DdTrackerFilterOptions {
  prStatus: string[];
  poStatus: string[];
  vendor: string[];
  orderStatus: string[];
  deliveryStatus: string[];
  invoiceType: string[];
  invoiceStatus: string[];
  paymentStatus: string[];
}

export interface DdTrackerEntry {
  id: string;
  seqNo: number;

  entryType: string | null;
  requisitionNo: string | null;
  poNo: string | null;
  vesselName: string | null;
  title: string | null;

  prStatus: string | null;
  orderStatus: string | null;
  readinessDate: string | null;
  exStock: string | null;
  supplyConfirmation: string | null;
  remarks: string | null;
  invoiceType: string | null;

  createdAt: string;
  updatedAt: string;

  prTitle: string | null;
  prStatusLive: string | null;
  prDepartment: string | null;
  prReqCategory: string | null;

  poTitle: string | null;
  poVendor: string | null;
  poReqCategory: string | null;
  poApprovedStatus: string | null;
  poInvoiceStatus: string | null;
  poBaseAmount: number | string | null;
  poBaseCurrency: string | null;
  poConfirmedDate: string | null;
  poSchdDelPort: string | null;
  poAgentName: string | null;
  poWarehouseName: string | null;
  poGrnNos: string | null;
  poDoNos: string | null;
  accountCodes?: string[];

  // Live-joined from smartpal_invoice_entries by po_nos — see backend/app/api/routes/dd_tracker.py.
  invoiceNumber: string | null;
  invoiceAmount: number | string | null;
  invoiceCurrency: string | null;
  invoiceStatus: string | null;
  // "Paid" / "Not Paid" — derived from smartpal_invoice_entries.paidStatus. Null when no invoice
  // has been raised against this PO yet.
  paymentStatus: string | null;

  // Computed, never stored — (readinessDate - poConfirmedDate), the vendor's actual lead time.
  // Null whenever either date is missing.
  leadDays: number | null;
}

// Request body for create/edit — everything optional, same "blank = clear" convention as the
// backend's strip-to-null validators.
export interface DdTrackerEntryInput {
  entryType?: string | null;
  requisitionNo?: string | null;
  poNo?: string | null;
  vesselName?: string | null;
  title?: string | null;
  prStatus?: string | null;
  orderStatus?: string | null;
  readinessDate?: string | null;
  exStock?: string | null;
  supplyConfirmation?: string | null;
  supplyPort?: string | null;
  remarks?: string | null;
  invoiceType?: string | null;
}

export interface PrLookupResult {
  requisitionNo: string;
  title: string | null;
  vesselName: string | null;
  reqCategory: string | null;
  status: string | null;
}

export interface PoLookupResult {
  poNo: string;
  title: string | null;
  vesselName: string | null;
  vendor: string | null;
  reqCategory: string | null;
  approvedStatus: string | null;
}

// ── Vendor Management ────────────────────────────────────────────────────────────

// Mirrors backend/app/schemas/vendor_management.py VendorMasterLookupResult — one row of the
// scraped SmartPAL vendor master, used by the "Add DD Vendor" picker.
export interface VendorMasterLookupResult {
  vendorCode: string;
  vendorName: string | null;
  vendorType: string | null;
  email: string | null;
  currency: string | null;
  city: string | null;
  country: string | null;
  state: string | null;
}

export interface VendorAttachmentSummary {
  id: string;
  fileName: string;
  contentType: string | null;
  sizeBytes: number;
  source: 'smartpal' | 'bank';
  downloadUrl: string;
}

// Mirrors backend/app/schemas/vendor_management.py VendorTrackerEntryOut. id/seqNo/createdAt/
// updatedAt are null for an "All Vendors" tab row with no vendor_tracker_entries row yet — every
// row action lazily materializes one via ensure-tracking on first use (see
// VendorManagementPage.tsx's ensureTrackingId). A "DD Vendors" tab row always has real values.
export interface VendorTrackerEntry {
  id: string | null;
  seqNo: number | null;
  vendorCode: string;
  isDdVendor: boolean;

  bankDetailsStatus: string;
  bankRequestSentAt: string | null;
  bankRequestSentByName: string | null;
  bankDetailsReceivedAt: string | null;
  bankDetailsReceivedByName: string | null;
  bankDetailsUpdatedAt: string | null;
  bankDetailsUpdatedByName: string | null;

  bankBeneficiaryName: string | null;
  bankName: string | null;
  bankBranchName: string | null;
  bankAccountNumber: string | null;
  bankIban: string | null;
  bankSwiftCode: string | null;

  bankVerificationCompleted: boolean;
  bankVerificationCompletedByName: string | null;
  bankVerificationCompletedAt: string | null;

  createdAt: string | null;
  updatedAt: string | null;

  // Live-joined from vendor_master_entries by vendorCode — null until the on-demand detail
  // scrape completes (see detailScrapePending).
  vendorName: string | null;
  vendorType: string | null;
  vendorEmail: string | null;
  vendorPhone1: string | null;
  vendorAddress: string | null;
  vendorCity: string | null;
  vendorCountry: string | null;
  vendorState: string | null;

  detailScrapePending: boolean;
  hasMandatoryDetails: boolean;
  bankDetailsCount: number;
  bankDetailsInPalComplete: boolean;
  bankDetailsInPalMissingFields: string[];
  bankDetailsInPalFieldLabels: string[];
  attachments: VendorAttachmentSummary[];
}

// A VendorTrackerEntry known to have a real backing vendor_tracker_entries row — used by every
// modal/action that needs an id to call its endpoint (Bank Request, Verification Reminder,
// Verification Complete). The "All Vendors" tab's id-less rows are narrowed to this via
// ensureTrackingId (VendorManagementPage.tsx) before any such modal opens.
export type TrackedVendorEntry = VendorTrackerEntry & {
  id: string;
  seqNo: number;
  createdAt: string;
  updatedAt: string;
};

export interface VendorBankRequestPreview {
  toEmail: string;
  ccEmails: string[];
  subject: string;
  body: string;
}

export interface VendorVerificationReminderPreview {
  toEmail: string;
  ccEmails: string[];
  subject: string;
  body: string;
}

// Request body for adding a vendor to the tracker.
export interface VendorTrackerEntryCreateInput {
  vendorCode: string;
}

// Mirrors backend/app/schemas/vendor_management.py VendorVesselBreakdownOut.
export interface VendorVesselBreakdown {
  vesselName: string;
  poCount: number;
}

// Mirrors backend/app/schemas/vendor_management.py VendorActivityOut — one row of the
// "Active / Inactive Vendors" tab. isActive/totalPos/latestPoNo/latestPoDate/vesselBreakdown are
// computed live from po_entries, not stored — see that schema's own docstring on the name-match
// caveat (po_entries has no reliable vendorCode to join against).
export interface VendorActivityEntry {
  vendorCode: string;
  vendorName: string | null;
  vendorType: string | null;
  email: string | null;
  // Best available phone number — phone_1, falling back to phone_2, then the first Vendor
  // Contacts sub-grid entry with a mobile/tel on file. Often null — see backend schema docstring.
  contactNumber: string | null;
  city: string | null;
  country: string | null;
  currency: string | null;

  isActive: boolean;
  totalPos: number;
  latestPoNo: string | null;
  latestPoDate: string | null;
  vesselBreakdown: VendorVesselBreakdown[];
}

// Mirrors backend/app/schemas/vendor_management.py VendorDetailBulkScrapeRunOut — progress of a
// "Scrape All Vendor Details" run (All Vendors tab).
export interface VendorDetailBulkScrapeRun {
  id: string;
  status: 'running' | 'completed' | 'failed';
  mode: 'gaps' | 'force';
  total: number;
  completed: number;
  succeeded: number;
  failed: number;
  currentVendorCode: string | null;
  startedAt: string;
  startedByName: string | null;
  finishedAt: string | null;
}

// Mirrors backend/app/schemas/vendor_management.py VendorBankDetailOut — a single SmartPAL Bank
// Details tab row, read-only.
export interface VendorBankDetail {
  id: string;
  beneficiaryName: string | null;
  branchName: string | null;
  bankName: string | null;
  country: string | null;
  bankCode: string | null;
  currency: string | null;
  accountNumber: string | null;
  iban: string | null;
  swiftCode: string | null;
  abaNo: string | null;
  isDefault: boolean;
  isActive: boolean;
}

// Mirrors backend/app/schemas/vendor_management.py VendorTrackerEntryDetailOut.
export interface VendorTrackerEntryDetail {
  contacts: Record<string, unknown>[];
  bankDetails: VendorBankDetail[];
}

// Mirrors backend/app/schemas/vendor_attachment.py VendorBankAttachmentOut.
export interface VendorBankAttachment {
  id: string;
  vendorTrackerEntryId: string;
  fileName: string;
  contentType: string;
  sizeBytes: number;
  uploadedBy: string;
  uploadedByName: string;
  uploadedAt: string;
  downloadUrl: string;
}

// Mirrors backend/app/schemas/vendor_attachment.py VendorMasterAttachmentOut.
export interface VendorMasterAttachment {
  id: string;
  vendorCode: string;
  fileName: string;
  contentType: string;
  sizeBytes: number;
  smartpalUploadedBy: string | null;
  smartpalUploadedAt: string | null;
  downloadUrl: string;
}

// Mirrors backend/app/schemas/dd_tracker.py AccountCodeAnalysisResponse and hierarchy.
export interface PoItemDetail {
  id: string;
  poNo: string;
  vesselName: string | null;
  itemType: 'ITEM' | 'ADDITIONAL' | string;
  accountCode: string | null;
  accountCodeDesc: string | null;
  partNumber: string | null;
  itemDescription: string | null;
  rob: number | null;
  unitPrice: number | null;
  quantity: number | null;
  discountPct: number | null;
  totalAmountInr: number | null;
  totalAmountUsd: number | null;
  poCurrency?: string | null;
  vesselCurrency?: string | null;
  amountPoCurrency?: number | null;
  amountVesselCurrency?: number | null;
  vatKey: string | null;
  vatPct: number | null;
  subAccountCode: string | null;
  analysisCode: string | null;
  clientCode: string | null;
  drawingNo: string | null;
  scrapedAt: string;
}

export interface AccountCodeSpendForPo {
  accountCode: string;
  accountCodeDesc: string | null;
  totalSpendInr: number;
  totalSpendUsd: number;
  itemCount: number;
  items: PoItemDetail[];
}

export interface PoAccountGroup {
  poNo: string;
  vesselName: string | null;
  poTitle: string | null;
  vendor: string | null;
  currency: string | null;
  poBaseAmount: number | null;
  totalSpendInr: number;
  totalSpendUsd: number;
  totalAccountCodes: number;
  totalItems: number;
  accountCodes: AccountCodeSpendForPo[];
}

export interface PoSpendForAccountCode {
  poNo: string;
  vesselName: string | null;
  poTitle: string | null;
  vendor: string | null;
  currency: string | null;
  poBaseAmount: number | null;
  paymentCurrency?: string | null;
  paymentStatus?: string | null;
  invoiceNumber?: string | null;
  invoiceAmount?: number | null;
  spendPoCurrency?: number;
  spendBaseCurrency?: number;
  baseCurrency?: string | null;
  totalSpendInr: number;
  totalSpendUsd: number;
  itemCount: number;
  items: PoItemDetail[];
}

export interface AccountCodeGroup {
  accountCode: string;
  accountCodeDesc: string | null;
  totalSpendInr: number;
  totalSpendUsd: number;
  totalPos: number;
  totalItems: number;
  pos: PoSpendForAccountCode[];
}

export interface AccountCodeAnalysisResponse {
  accountCodes?: AccountCodeGroup[];
  pos: PoAccountGroup[];
  totalPos: number;
  totalVessels: number;
  totalAccountCodes: number;
  totalItems: number;
  grandTotalSpendInr: number;
  grandTotalSpendUsd: number;
  grandTotalSpendEur?: number;
  vesselOptions: string[];
  accountCodeOptions: string[];
}


export interface SyncPoItemsResponse {
  scrapedPos: number;
  items: number;
  addAmounts: number;
  errors: number;
  message?: string | null;
}

export interface DirectoryUser {
  displayName: string | null;
  mail: string | null;
  userPrincipalName: string | null;
  jobTitle: string | null;
}

// ---- Vendor Orders (GET /vendor-orders/*) ----
export interface VendorOrdersVendor {
  vendorCode: string;
  vendorName: string | null;
  totalPos: number;
}

export interface VendorOrderInvoice {
  smartpalInvoiceId: number;
  invoiceNo: string | null;
  vendorInvoiceNo: string | null;
  amount: number | string | null;
  currencyCode: string | null;
  status: string | null;
  registeredAt: string | null;
  finallyApprovedAt: string | null;
  paid: boolean;
  paidAt: string | null;
  approvalDays: number | null;
  paymentDays: number | null;
  waitingDays: number | null;
}

export interface VendorOrderPo {
  poNo: string;
  title: string | null;
  vesselName: string | null;
  reqCategory: string | null;
  baseAmount: number | string | null;
  baseCurrency: string | null;
  approvedStatus: string | null;
  createdDate: string | null;
  approvedDate: string | null;
  poApprovalDays: number | null;
  expectedDeliveryDate: string | null;
  received: boolean;
  grnNos: string | null;
  invoiceStatus: string | null;
  invoices: VendorOrderInvoice[];
}

export interface VendorOrdersSummary {
  totalPos: number;
  receivedPos: number;
  pendingReceiptPos: number;
  totalInvoices: number;
  paidInvoices: number;
  unpaidInvoices: number;
  avgPoApprovalDays: number | null;
  avgInvoiceApprovalDays: number | null;
  avgDaysToPay: number | null;
  oldestUnpaidWaitingDays: number | null;
}

export interface VendorOrdersDetail {
  vendorCode: string;
  vendorName: string | null;
  summary: VendorOrdersSummary;
  pos: VendorOrderPo[];
  unlinkedInvoices: VendorOrderInvoice[];
}
