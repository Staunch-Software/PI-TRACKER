import { useEffect, useMemo, useRef, useState } from 'react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRole } from '../../auth/useRole';
import { api, ApiError } from '../../lib/api';
import type {
  PaginatedResult,
  TrackedVendorEntry,
  VendorActivityEntry,
  VendorDetailBulkScrapeRun,
  VendorMasterLookupResult,
  VendorTrackerEntry,
} from '../../shared';
import { SearchableSelect, type SearchableSelectOption } from '../common/SearchableSelect';
import { Toast } from '../common/Toast';
import { SearchIcon } from '../common/SearchIcon';
import { PaginationBar } from '../common/PaginationBar';
import { ConfirmDialog } from '../modals/ConfirmDialog';
import { VendorAttachmentsModal } from './VendorAttachmentsModal';
import { VendorBankRequestModal } from './VendorBankRequestModal';
import { VendorActivityTable } from './VendorActivityTable';
import { VendorManagementTable } from './VendorManagementTable';
import { VendorVerificationCompleteModal } from './VendorVerificationCompleteModal';
import { VendorVerificationReminderModal } from './VendorVerificationReminderModal';

import '../../pages/Tracker.css';
import './VendorManagement.css';

const DEFAULT_PAGE_SIZE = 50;
// A tracked vendor's detail fields are still "Refreshing…" from the background scrape for a few
// seconds after Add/Refresh — poll briefly rather than requiring a manual reload to see it
// resolve. Restored 2026-11-04: the All/DD tabs rewrite had silently dropped this.
const PENDING_REFETCH_MS = 4000;
const BULK_SCRAPE_POLL_MS = 4000;

type VendorTab = 'dd' | 'all' | 'anms' | 'activity';

function anyRowPending(items: VendorTrackerEntry[]): boolean {
  return items.some((e) => e.detailScrapePending);
}

function buildListUrl(path: string, search: string, page: number, pageSize: number = DEFAULT_PAGE_SIZE): string {
  return `${path}?${new URLSearchParams({ search, page: String(page), page_size: String(pageSize) }).toString()}`;
}

export function VendorManagementPage() {
  const { canEdit } = useRole();
  const [activeTab, setActiveTab] = useState<VendorTab>('dd');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [pickerValue, setPickerValue] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [attachmentsEntry, setAttachmentsEntry] = useState<TrackedVendorEntry | null>(null);
  const [bankRequestEntry, setBankRequestEntry] = useState<TrackedVendorEntry | null>(null);
  const [verificationReminderEntry, setVerificationReminderEntry] = useState<TrackedVendorEntry | null>(null);
  const [verificationCompleteEntry, setVerificationCompleteEntry] = useState<TrackedVendorEntry | null>(null);
  const [removeConfirmEntry, setRemoveConfirmEntry] = useState<TrackedVendorEntry | null>(null);
  const [isExportingAll, setIsExportingAll] = useState(false);

  const queryClient = useQueryClient();

  function switchTab(tab: VendorTab) {
    setActiveTab(tab);
    setSearch('');
    setPage(1);
  }

  function invalidateLists() {
    queryClient.invalidateQueries({ queryKey: ['vendor-tracker'] });
    queryClient.invalidateQueries({ queryKey: ['vendor-tracker-all'] });
    queryClient.invalidateQueries({ queryKey: ['vendor-tracker-anms'] });
    queryClient.invalidateQueries({ queryKey: ['vendor-tracker-count'] });
    queryClient.invalidateQueries({ queryKey: ['vendor-tracker-all-count'] });
    queryClient.invalidateQueries({ queryKey: ['vendor-tracker-anms-count'] });
  }

  const vendorOptionsQuery = useQuery({
    queryKey: ['vendor-options'],
    queryFn: () => api.get<VendorMasterLookupResult[]>('/vendor-management/vendor-options'),
  });

  // Lightweight counts for the tab bar badges — fetched regardless of which tab is active (both
  // are cheap, page_size=1 reads) so switching tabs doesn't need to wait on a count.
  const ddCountQuery = useQuery({
    queryKey: ['vendor-tracker-count'],
    queryFn: () => api.get<PaginatedResult<VendorTrackerEntry>>(buildListUrl('/vendor-management', '', 1, 1)),
  });
  const allCountQuery = useQuery({
    queryKey: ['vendor-tracker-all-count'],
    queryFn: () => api.get<PaginatedResult<VendorTrackerEntry>>(buildListUrl('/vendor-management/all', '', 1, 1)),
  });
  const anmsCountQuery = useQuery({
    queryKey: ['vendor-tracker-anms-count'],
    queryFn: () => api.get<PaginatedResult<VendorTrackerEntry>>(buildListUrl('/vendor-management/anms', '', 1, 1)),
  });
  const activityCountQuery = useQuery({
    queryKey: ['vendor-activity-count'],
    queryFn: () => api.get<PaginatedResult<VendorActivityEntry>>(buildListUrl('/vendor-management/activity', '', 1, 1)),
  });

  const ddEntriesQuery = useQuery({
    queryKey: ['vendor-tracker', search, page, pageSize],
    queryFn: () => api.get<PaginatedResult<VendorTrackerEntry>>(buildListUrl('/vendor-management', search, page, pageSize)),
    enabled: activeTab === 'dd',
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (anyRowPending(query.state.data?.items ?? []) ? PENDING_REFETCH_MS : false),
  });

  const allEntriesQuery = useQuery({
    queryKey: ['vendor-tracker-all', search, page, pageSize],
    queryFn: () => api.get<PaginatedResult<VendorTrackerEntry>>(buildListUrl('/vendor-management/all', search, page, pageSize)),
    enabled: activeTab === 'all',
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (anyRowPending(query.state.data?.items ?? []) ? PENDING_REFETCH_MS : false),
  });

  const anmsEntriesQuery = useQuery({
    queryKey: ['vendor-tracker-anms', search, page, pageSize],
    queryFn: () => api.get<PaginatedResult<VendorTrackerEntry>>(buildListUrl('/vendor-management/anms', search, page, pageSize)),
    enabled: activeTab === 'anms',
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (anyRowPending(query.state.data?.items ?? []) ? PENDING_REFETCH_MS : false),
  });

  const entriesQuery =
    activeTab === 'dd'
      ? ddEntriesQuery
      : activeTab === 'all'
      ? allEntriesQuery
      : anmsEntriesQuery;
  const totalPages = entriesQuery.data ? Math.max(1, Math.ceil(entriesQuery.data.total / pageSize)) : 1;

  const vendorPickerOptions: SearchableSelectOption[] = useMemo(() => {
    const alreadyDd = new Set((ddEntriesQuery.data?.items ?? []).map((e) => e.vendorCode));
    return (vendorOptionsQuery.data ?? [])
      .filter((v) => !alreadyDd.has(v.vendorCode))
      .map((v) => ({ value: v.vendorCode, label: v.vendorName ? `${v.vendorName} (${v.vendorCode})` : v.vendorCode }));
  }, [vendorOptionsQuery.data, ddEntriesQuery.data]);

  const addMutation = useMutation({
    mutationFn: (vendorCode: string) => api.post<VendorTrackerEntry>('/vendor-management', { vendorCode }),
    onSuccess: () => {
      invalidateLists();
      setPickerValue('');
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to add vendor.'),
  });

  // Get-or-create the backing vendor_tracker_entries row for an "All Vendors" tab row that
  // doesn't have one yet (id === null) — every action below calls this first. A no-op (no network
  // call) when the row already has an id, so the exact same handlers work for both tabs.
  const ensureTrackingMutation = useMutation({
    mutationFn: (vendorCode: string) =>
      api.post<VendorTrackerEntry>(`/vendor-management/by-vendor-code/${encodeURIComponent(vendorCode)}/ensure-tracking`, {}),
  });

  async function ensureTrackingId(entry: VendorTrackerEntry): Promise<TrackedVendorEntry> {
    if (entry.id) return entry as TrackedVendorEntry;
    try {
      const created = await ensureTrackingMutation.mutateAsync(entry.vendorCode);
      invalidateLists();
      return created as TrackedVendorEntry;
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to start tracking this vendor.');
      throw err;
    }
  }

  const refreshMutation = useMutation({
    mutationFn: (entryId: string) => api.post<VendorTrackerEntry>(`/vendor-management/${entryId}/refresh`, {}),
    onSuccess: invalidateLists,
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to refresh vendor.'),
  });

  const markReceivedMutation = useMutation({
    mutationFn: (entryId: string) => api.post<VendorTrackerEntry>(`/vendor-management/${entryId}/mark-bank-received`, {}),
    onSuccess: invalidateLists,
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to mark bank details received.'),
  });

  // DD Vendors tab only — stops tracking this vendor (deletes its vendor_tracker_entries row). The
  // vendor itself still exists in SmartPAL and reappears under "All Vendors"/"+ Add DD Vendor" if
  // someone wants to track it again later; this only removes it from the DD list.
  const removeMutation = useMutation({
    mutationFn: (entryId: string) => api.delete(`/vendor-management/${entryId}`),
    onSuccess: invalidateLists,
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to remove vendor.'),
    onSettled: () => setRemoveConfirmEntry(null),
  });

  function handleRemove(entry: VendorTrackerEntry) {
    if (!entry.id) return;
    setRemoveConfirmEntry(entry as TrackedVendorEntry);
  }

  async function handleRefresh(entry: VendorTrackerEntry) {
    const tracked = await ensureTrackingId(entry).catch(() => null);
    if (tracked) refreshMutation.mutate(tracked.id);
  }
  async function handleMarkReceived(entry: VendorTrackerEntry) {
    const tracked = await ensureTrackingId(entry).catch(() => null);
    if (tracked) markReceivedMutation.mutate(tracked.id);
  }
  async function handleSendBankRequest(entry: VendorTrackerEntry) {
    setError(null);
    const tracked = await ensureTrackingId(entry).catch(() => null);
    if (tracked) setBankRequestEntry(tracked);
  }
  async function handleSendVerificationReminder(entry: VendorTrackerEntry) {
    setError(null);
    const tracked = await ensureTrackingId(entry).catch(() => null);
    if (tracked) setVerificationReminderEntry(tracked);
  }
  async function handleOpenVerificationComplete(entry: VendorTrackerEntry) {
    setError(null);
    const tracked = await ensureTrackingId(entry).catch(() => null);
    if (tracked) setVerificationCompleteEntry(tracked);
  }
  async function handleOpenDocuments(entry: VendorTrackerEntry) {
    setError(null);
    const tracked = await ensureTrackingId(entry).catch(() => null);
    if (tracked) setAttachmentsEntry(tracked);
  }

  async function handleExportExcel(tab: Exclude<VendorTab, 'activity'>) {
    setError(null);
    setIsExportingAll(true);
    try {
      const params = new URLSearchParams();
      if (search.trim()) params.set('search', search.trim());
      const qs = params.toString();
      const endpointMap: Record<Exclude<VendorTab, 'activity'>, { url: string; fallback: string }> = {
        dd: { url: '/vendor-management/dd/export', fallback: 'DD_Vendors_Details.xlsx' },
        all: { url: '/vendor-management/all/export', fallback: 'All_Vendors_Details.xlsx' },
        anms: { url: '/vendor-management/anms/export', fallback: 'ANMS_Vendors_Details.xlsx' },
      };
      const target = endpointMap[tab];
      const { blob, filename } = await api.getBlob(`${target.url}${qs ? `?${qs}` : ''}`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename ?? target.fallback;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to export vendors.');
    } finally {
      setIsExportingAll(false);
    }
  }

  // "Scrape All Vendor Details" (All Vendors tab only) — see detail_scraper.py's
  // run_bulk_detail_scrape. Polls while a run is in progress so the button/progress readout stays
  // live without the user doing anything, same polling style as the per-row pending state above.
  const bulkScrapeStatusQuery = useQuery({
    queryKey: ['vendor-bulk-scrape-status'],
    queryFn: () => api.get<VendorDetailBulkScrapeRun | null>('/vendor-management/all/bulk-refresh/status'),
    refetchInterval: (query) => (query.state.data?.status === 'running' ? BULK_SCRAPE_POLL_MS : false),
  });

  const startBulkScrapeMutation = useMutation({
    mutationFn: (force: boolean) =>
      api.post<VendorDetailBulkScrapeRun>(`/vendor-management/all/bulk-refresh?force=${force}`, {}),
    onSuccess: (run) => {
      queryClient.setQueryData(['vendor-bulk-scrape-status'], run);
      if (run.status === 'completed') invalidateLists();
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to start bulk scrape.'),
  });

  const bulkRun = bulkScrapeStatusQuery.data;
  const bulkRunning = bulkRun?.status === 'running';

  // Once a polled-to-completion run flips away from "running", refresh the All Vendors list so
  // newly-scraped vendor details actually show up without the user doing anything else.
  const wasBulkRunningRef = useRef(false);
  useEffect(() => {
    if (wasBulkRunningRef.current && !bulkRunning) invalidateLists();
    wasBulkRunningRef.current = bulkRunning;
  }, [bulkRunning]);

  return (
    <div className="tracker-page vendor-management-page">
      <div className="tracker-page-header vendor-management-header-bar">
        <div className="vendor-management-title-group">
          <h1 className="tracker-page-title">Vendor Management</h1>
          <div className="tracker-page-count">
            <span className="count-number">{activeTab === 'activity' ? activityCountQuery.data?.total ?? 0 : entriesQuery.data?.total ?? 0}</span>
            <span className="count-label">Vendors</span>
          </div>
        </div>
        <p className="vendor-management-auto-note">
          &ldquo;DD Vendors&rdquo; are vendors explicitly added for the bank-details-request/verification workflow &mdash; &ldquo;All Vendors&rdquo;
          is the full SmartPAL vendor master &mdash; &ldquo;ANMS Vendor&rdquo; shows only AMNS / ANMS fleet vendors &mdash; &ldquo;Active/Inactive
          Vendors&rdquo; shows whether we&apos;ve ever placed a PO with each vendor, with a vessel-wise breakdown. Every action
          works the same in any tab; taking one on a vendor that isn&apos;t a DD Vendor yet just starts tracking it.
        </p>
      </div>

      <div className="vendor-docs-tabs vendor-management-tabs" role="tablist" aria-label="Vendor lists">
        <button type="button" role="tab" aria-selected={activeTab === 'dd'} className={`vendor-docs-tab-btn ${activeTab === 'dd' ? 'active' : ''}`} onClick={() => switchTab('dd')}>
          DD Vendors
          <span className="vendor-docs-tab-count">{ddCountQuery.data?.total ?? '—'}</span>
        </button>
        <button type="button" role="tab" aria-selected={activeTab === 'all'} className={`vendor-docs-tab-btn ${activeTab === 'all' ? 'active' : ''}`} onClick={() => switchTab('all')}>
          All Vendors
          <span className="vendor-docs-tab-count">{allCountQuery.data?.total ?? '—'}</span>
        </button>
        <button type="button" role="tab" aria-selected={activeTab === 'anms'} className={`vendor-docs-tab-btn ${activeTab === 'anms' ? 'active' : ''}`} onClick={() => switchTab('anms')}>
          ANMS Vendor
          <span className="vendor-docs-tab-count">{anmsCountQuery.data?.total ?? '—'}</span>
        </button>
        <button type="button" role="tab" aria-selected={activeTab === 'activity'} className={`vendor-docs-tab-btn ${activeTab === 'activity' ? 'active' : ''}`} onClick={() => switchTab('activity')}>
          Active/Inactive Vendors
          <span className="vendor-docs-tab-count">{activityCountQuery.data?.total ?? '—'}</span>
        </button>
      </div>

      {activeTab === 'activity' ? (
        <VendorActivityTable />
      ) : (
        <>
      <div className="tracker-toolbar">
        <div className="tracker-search-wrap">
          <SearchIcon />
          <input
            type="search"
            placeholder={
              activeTab === 'dd'
                ? 'Search tracked vendors by code…'
                : activeTab === 'anms'
                ? 'Search ANMS vendors by code or name…'
                : 'Search vendors by code or name…'
            }
            value={search}
            onChange={(e) => {
              setPage(1);
              setSearch(e.target.value);
            }}
          />
        </div>
        <div className="tracker-toolbar-spacer" />
        <div className="vendor-toolbar-actions">
          <button
            type="button"
            className="btn-tracker-action btn-tracker-primary"
            onClick={() => handleExportExcel(activeTab)}
            disabled={isExportingAll}
            title="Download vendor details and document names to Excel"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
              <polyline points="7 10 12 15 17 10" />
              <line x1="12" y1="15" x2="12" y2="3" />
            </svg>
            <span>{isExportingAll ? 'Exporting…' : 'Export to Excel'}</span>
          </button>
          {canEdit && activeTab === 'dd' && (
            <SearchableSelect
              options={vendorPickerOptions}
              value={pickerValue}
              onChange={(v) => {
                setPickerValue(v);
                if (v) addMutation.mutate(v);
              }}
              placeholder="+ Add DD Vendor"
            />
          )}
          {canEdit && activeTab === 'all' && (
            bulkRunning && bulkRun ? (
              <div className="vendor-bulk-scrape-progress" title={bulkRun.currentVendorCode ? `Currently: ${bulkRun.currentVendorCode}` : undefined}>
                <div className="tracker-loading-spinner" style={{ width: 16, height: 16 }} />
                <span>
                  {bulkRun.mode === 'force' ? 'Force-refreshing' : 'Scraping'} vendor details… {bulkRun.completed} / {bulkRun.total}
                  {bulkRun.failed > 0 ? ` (${bulkRun.failed} failed)` : ''}
                </span>
              </div>
            ) : (
              <>
                <button
                  className="btn-tracker-action btn-tracker-secondary"
                  onClick={() => startBulkScrapeMutation.mutate(false)}
                  disabled={startBulkScrapeMutation.isPending}
                  title="Detail-scrapes every vendor that's never had its address/phone/bank details pulled from SmartPAL yet — can take a while for a large batch."
                >
                  Scrape All Vendor Details
                </button>
                <button
                  className="btn-tracker-action btn-tracker-secondary"
                  onClick={() => {
                    if (
                      window.confirm(
                        "Force refresh every vendor's details from SmartPAL, including ones already scraped before? This re-scrapes the entire fleet (can take many hours) and blocks other vendor scrapes while it runs."
                      )
                    ) {
                      startBulkScrapeMutation.mutate(true);
                    }
                  }}
                  disabled={startBulkScrapeMutation.isPending}
                  title="Re-scrapes every vendor's address/phone/bank details from SmartPAL, even ones already scraped before — use this when SmartPAL's own data changed after the first scrape. Takes much longer than 'Scrape All Vendor Details'."
                >
                  Force Refresh All Vendors
                </button>
              </>
            )
          )}
        </div>
      </div>

      {entriesQuery.isLoading ? (
        <div className="tracker-table-card">
          <div className="tracker-loading">
            <div className="tracker-loading-spinner" />
            <div>Loading vendors…</div>
          </div>
        </div>
      ) : entriesQuery.isError ? (
        <div className="tracker-table-card">
          <div className="tracker-error">Failed to load vendors.</div>
        </div>
      ) : (
        <>
          <VendorManagementTable
            entries={entriesQuery.data?.items ?? []}
            page={page}
            pageSize={pageSize}
            canEdit={canEdit}
            isRefreshPending={refreshMutation.isPending || ensureTrackingMutation.isPending}
            onRefresh={handleRefresh}
            isMarkReceivedPending={markReceivedMutation.isPending || ensureTrackingMutation.isPending}
            onMarkReceived={handleMarkReceived}
            onSendBankRequest={handleSendBankRequest}
            onSendVerificationReminder={handleSendVerificationReminder}
            onOpenVerificationComplete={handleOpenVerificationComplete}
            onOpenDocuments={handleOpenDocuments}
            showRemoveAction={activeTab === 'dd'}
            isRemovePending={removeMutation.isPending}
            onRemove={handleRemove}
            emptyMessage={
              activeTab === 'dd'
                ? 'No vendors are being tracked yet.'
                : activeTab === 'anms'
                ? 'No ANMS vendors match the current search.'
                : 'No vendors match the current search.'
            }
          />
          <PaginationBar
            page={page}
            totalPages={totalPages}
            pageSize={pageSize}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
            totalCount={entriesQuery.data?.total}
            totalLabel="vendors"
          />
        </>
      )}
        </>
      )}

      {attachmentsEntry && (
        <VendorAttachmentsModal entry={attachmentsEntry} canEdit={canEdit} onClose={() => setAttachmentsEntry(null)} />
      )}

      {bankRequestEntry && (
        <VendorBankRequestModal
          entry={bankRequestEntry}
          onSent={() => {
            invalidateLists();
            setBankRequestEntry(null);
          }}
          onClose={() => setBankRequestEntry(null)}
        />
      )}

      {verificationReminderEntry && (
        <VendorVerificationReminderModal
          entry={verificationReminderEntry}
          onSent={() => {
            invalidateLists();
            setVerificationReminderEntry(null);
          }}
          onClose={() => setVerificationReminderEntry(null)}
        />
      )}

      {verificationCompleteEntry && (
        <VendorVerificationCompleteModal
          entry={verificationCompleteEntry}
          onCompleted={() => {
            invalidateLists();
            setVerificationCompleteEntry(null);
          }}
          onClose={() => setVerificationCompleteEntry(null)}
        />
      )}

      {removeConfirmEntry && (
        <ConfirmDialog
          title="Remove DD Vendor"
          message={`Remove ${removeConfirmEntry.vendorName ?? removeConfirmEntry.vendorCode} from the DD Vendors list? This does not delete the vendor itself.`}
          confirmLabel="Remove"
          confirmingLabel="Removing…"
          variant="danger"
          isConfirming={removeMutation.isPending}
          onConfirm={() => removeMutation.mutate(removeConfirmEntry.id)}
          onCancel={() => setRemoveConfirmEntry(null)}
        />
      )}

      {error && <Toast type="error" message={error} onClose={() => setError(null)} duration={5000} />}
    </div>
  );
}
