import { useState, useRef, useEffect, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import type {
  PaginatedResult,
  PendingItem,
  PendingItemsCountEntry,
  PendingItemsFilterOptions,
  PendingStageSummaryResponse,
} from '../../shared';
import { roleLabel } from '../../shared';
import { SearchIcon } from '../common/SearchIcon';
import { PaginationBar } from '../common/PaginationBar';
import { PendingDashboardPage } from './PendingDashboardPage';
import { VendorPaymentPage } from './VendorPaymentPage';
import {
  PendingGroupedDetailedTable,
  type GroupedSortColumn,
} from './PendingGroupedDetailedTable';
import { PendingItemsMailModal } from '../modals/PendingItemsMailModal';
import { VesselPrMailModal } from '../modals/VesselPrMailModal';
import { InvoiceDisputeMailModal } from '../modals/InvoiceDisputeMailModal';

import '../../pages/Tracker.css';
import './PendingItems.css';

/* ── Vector SVG Icons (Zero Emojis) ── */
function MailIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function ShipIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.5 0 2.5 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1" />
      <path d="M19.38 20A11.6 11.6 0 0 0 21 14l-9-4-9 4c0 2.9.94 5.34 2.81 7.76" />
      <path d="M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6" />
      <path d="M12 2v3" />
    </svg>
  );
}

function FlameIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z" />
    </svg>
  );
}

function ClockIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <polyline points="12 6 12 12 16 14" />
    </svg>
  );
}

function ListIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="8" y1="6" x2="21" y2="6" />
      <line x1="8" y1="12" x2="21" y2="12" />
      <line x1="8" y1="18" x2="21" y2="18" />
      <line x1="3" y1="6" x2="3.01" y2="6" />
      <line x1="3" y1="12" x2="3.01" y2="12" />
      <line x1="3" y1="18" x2="3.01" y2="18" />
    </svg>
  );
}

function StageIcon({ stage }: { stage: Stage }) {
  if (stage === 'Requisition') {
    return (
      <svg className="pending-stage-tab-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
        <polyline points="14 2 14 8 20 8" />
        <line x1="16" y1="13" x2="8" y2="13" />
        <line x1="16" y1="17" x2="8" y2="17" />
      </svg>
    );
  }
  if (stage === 'Purchase Order') {
    return (
      <svg className="pending-stage-tab-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
        <path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z" />
        <line x1="3" y1="6" x2="21" y2="6" />
        <path d="M16 10a4 4 0 0 1-8 0" />
      </svg>
    );
  }
  return (
    <svg className="pending-stage-tab-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z" />
      <path d="M16 8h-6a2 2 0 1 0 0 4h4a2 2 0 1 1 0 4H8" />
      <path d="M12 17.5v-11" />
    </svg>
  );
}

function isCriticalPr(item: PendingItem): boolean {
  return item.critical === true;
}

function isAgeing90Pr(item: PendingItem): boolean {
  return (item.ageingDays ?? 0) > 90;
}

type SortColumn = 'referenceNo' | 'title' | 'vesselName' | 'vendor' | 'status' | 'ownerName' | 'ageingDays' | 'referenceDate';

const STAGES = ['Requisition', 'Purchase Order', 'Invoice'] as const;
type Stage = (typeof STAGES)[number];

type OwnerRoleFilter = 'ALL' | 'TSI' | 'TA' | 'Disputed' | 'Open PO';

interface PendingItemFilters {
  search: string;
  vesselName: string[];
  ownerName: string[];
  ageingBracket: string;
}

const DEFAULT_FILTERS: PendingItemFilters = {
  search: '',
  vesselName: [],
  ownerName: [],
  ageingBracket: '',
};

const AGEING_OPTIONS = [
  { label: '90+ Days', value: '90+ Days' },
  { label: '30 to 90 Days', value: '30 to 90 Days' },
  { label: 'Below 30 Days', value: 'Below 30 Days' },
];

function buildQueryParams(
  stage: Stage,
  ownerRoleFilter: OwnerRoleFilter,
  filters: PendingItemFilters,
  sortBy: SortColumn | null,
  sortDir: 'asc' | 'desc',
  page: number,
  pageSize: number,
  critical?: boolean | null
): URLSearchParams {
  const params = new URLSearchParams();
  params.append('stage', stage);
  if (ownerRoleFilter !== 'ALL') {
    params.append('owner_role', ownerRoleFilter);
  }
  if (filters.search) params.set('search', filters.search);
  filters.vesselName.forEach((v) => params.append('vessel_name', v));
  filters.ownerName.forEach((o) => params.append('owner_name', o));
  if (filters.ageingBracket) {
    params.set('ageing_bracket', filters.ageingBracket);
  }
  if (critical !== undefined && critical !== null) {
    params.set('critical', String(critical));
  }
  if (sortBy) {
    params.set('sort_by', sortBy);
    params.set('sort_dir', sortDir);
  }
  params.set('page', String(page));
  params.set('page_size', String(pageSize));
  return params;
}

function formatDisplayDate(dateStr: string | null): string {
  if (!dateStr) return '—';
  try {
    const d = new Date(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sept', 'Oct', 'Nov', 'Dec'];
    return `${d.getDate()} ${months[d.getMonth()]} ${d.getFullYear()}`;
  } catch {
    return dateStr;
  }
}

function parseAmountValue(amount: number | string | null | undefined): number | null {
  if (amount === null || amount === undefined || amount === '') return null;
  const num = typeof amount === 'string' ? Number(amount) : amount;
  return Number.isNaN(num) ? null : num;
}

function getCurrencyClass(currency: string): string {
  const c = currency.trim().toUpperCase();
  if (c === 'USD') return 'currency-usd';
  if (c === 'EUR') return 'currency-eur';
  if (c === 'INR') return 'currency-inr';
  return 'currency-other';
}

function renderAmountCell(
  amount: number | string | null | undefined,
  currency: string | null | undefined,
  variant: 'po' | 'invoice' | 'diff'
) {
  const num = parseAmountValue(amount);
  if (num === null) {
    return <span className="amount-empty">—</span>;
  }

  const locale = currency?.trim().toUpperCase() === 'INR' ? 'en-IN' : 'en-US';
  const formatted = num.toLocaleString(locale, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  const valueClass =
    variant === 'diff'
      ? num < 0
        ? 'amount-value-negative'
        : num > 0
          ? 'amount-value-positive'
          : 'amount-value-zero'
      : variant === 'invoice'
        ? 'amount-value-invoice'
        : 'amount-value-po';

  return (
    <span className="amount-display">
      {currency && (
        <span className={`amount-currency-tag ${getCurrencyClass(currency)}`}>
          {currency.trim().toUpperCase()}
        </span>
      )}
      <span className={`amount-value ${valueClass}`}>{formatted}</span>
    </span>
  );
}

function getAgeingClass(days: number | null): string {
  if (days === null) return '';
  if (days > 90) return 'ageing-red';
  if (days >= 30) return 'ageing-yellow';
  return 'ageing-green';
}

function renderStatusPill(
  stage: Stage,
  status: string | null,
  ownerRole: string,
  dispute?: { disputedBy?: string | null; disputedAt?: string | null; disputedRemarks?: string | null }
) {
  const s = status || '—';
  const lower = s.toLowerCase();
  const isPending = lower.includes('pending');
  const isApproved = lower.includes('approved');
  const isDisputed = lower === 'disputed';
  const isOpenPo = ownerRole === 'Open PO';

  let label = s;
  if (stage === 'Requisition') {
    if (s === 'Pending') label = `Pending (${roleLabel('TSI')})`;
    else if (s === 'Approved') label = `Pending (${roleLabel('TA')})`;
  } else if (stage === 'Purchase Order') {
    if (isOpenPo) label = s; // show SmartPAL's own status (usually "Finally Approved") as-is
    else if (s === 'Pending') label = `Pending (${roleLabel('TA')})`;
    else if (s === 'Approved') label = `Approved (${roleLabel('TSI')})`;
  } else if (stage === 'Invoice') {
    if (isPending) label = `Pending (${roleLabel(ownerRole)})`;
    else if (isApproved) label = `Approved (${roleLabel(ownerRole)})`;
  }

  const pillClass = isDisputed ? 'status-disputed' : isOpenPo ? 'status-open-po' : isPending ? 'status-pending' : isApproved ? 'status-approved' : 'status-neutral';

  let title: string | undefined;
  if (isDisputed && dispute && (dispute.disputedBy || dispute.disputedRemarks)) {
    const when = dispute.disputedAt ? formatDisplayDate(dispute.disputedAt) : null;
    title = [
      dispute.disputedBy ? `Disputed by: ${dispute.disputedBy}` : null,
      when ? `Date: ${when}` : null,
      dispute.disputedRemarks ? `Remarks: ${dispute.disputedRemarks}` : null,
    ]
      .filter(Boolean)
      .join('\n');
  }

  return (
    <span className={`pending-status-pill ${pillClass}`} title={title}>
      <span className="status-dot" />
      {label}
    </span>
  );
}

interface DropdownProps {
  label: string;
  value: string;
  options: { label: string; value: string }[];
  onChange: (val: string) => void;
}

function Dropdown({ label, value, options, onChange }: DropdownProps) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    if (open) {
      document.addEventListener('mousedown', handleClickOutside);
      return () => document.removeEventListener('mousedown', handleClickOutside);
    }
  }, [open]);

  const displayLabel = value || label;
  const hasValue = Boolean(value && value !== label);

  return (
    <div className="toolbar-dropdown" ref={ref}>
      <button
        type="button"
        className={`toolbar-dropdown-btn ${hasValue ? 'has-value' : ''}`}
        onClick={() => setOpen(!open)}
      >
        <span>{displayLabel}</span>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>
      {open && (
        <div className="toolbar-dropdown-menu">
          <button
            type="button"
            className={`toolbar-dropdown-item ${!value ? 'selected' : ''}`}
            onClick={() => {
              onChange('');
              setOpen(false);
            }}
          >
            {label}
          </button>
          {options.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`toolbar-dropdown-item ${value === opt.value ? 'selected' : ''}`}
              onClick={() => {
                onChange(opt.value);
                setOpen(false);
              }}
            >
              <span>{opt.label}</span>
              {value === opt.value && (
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

interface MultiSelectDropdownProps {
  label: string;
  values: string[];
  options: { label: string; value: string }[];
  onChange: (vals: string[]) => void;
}

function MultiSelectDropdown({ label, values, options, onChange }: MultiSelectDropdownProps) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    if (open) {
      document.addEventListener('mousedown', handleClickOutside);
      return () => document.removeEventListener('mousedown', handleClickOutside);
    }
  }, [open]);

  const hasValue = values.length > 0;
  const displayLabel = values.length === 0 ? label : values.length === 1 ? values[0] : `${values.length} selected`;

  function toggle(val: string) {
    onChange(values.includes(val) ? values.filter((v) => v !== val) : [...values, val]);
  }

  return (
    <div className="toolbar-dropdown" ref={ref}>
      <button
        type="button"
        className={`toolbar-dropdown-btn ${hasValue ? 'has-value' : ''}`}
        onClick={() => setOpen(!open)}
      >
        <span>{displayLabel}</span>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>
      {open && (
        <div className="toolbar-dropdown-menu">
          <div className="toolbar-dropdown-menu-actions">
            <button type="button" className="toolbar-dropdown-menu-action-btn" onClick={() => onChange(options.map((o) => o.value))}>
              Select all
            </button>
            <button type="button" className="toolbar-dropdown-menu-action-btn" onClick={() => onChange([])}>
              Clear
            </button>
          </div>
          {options.map((opt) => (
            <label key={opt.value} className="toolbar-dropdown-checkbox-item">
              <input type="checkbox" checked={values.includes(opt.value)} onChange={() => toggle(opt.value)} />
              <span>{opt.label}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

export function PendingItemsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const viewParam = searchParams.get('view');
  const activeView = viewParam === 'items' ? 'items' : viewParam === 'vendorPayment' ? 'vendorPayment' : 'dashboard';

  function setActiveView(view: 'dashboard' | 'items' | 'vendorPayment') {
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (view === 'dashboard') {
        next.delete('view');
      } else {
        next.set('view', view);
      }
      return next;
    });
  }

  const [stage, setStage] = useState<Stage>('Requisition');
  const [ownerRoleFilter, setOwnerRoleFilter] = useState<OwnerRoleFilter>('ALL');
  const [filters, setFilters] = useState<PendingItemFilters>(DEFAULT_FILTERS);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [sortBy, setSortBy] = useState<SortColumn | null>('ageingDays');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [isMailModalOpen, setIsMailModalOpen] = useState(false);
  const [mailSuccessMessage, setMailSuccessMessage] = useState<string | null>(null);
  const [disputeMailInvoiceNo, setDisputeMailInvoiceNo] = useState<string | null>(null);

  const [prTab, setPrTab] = useState<'all' | 'critical' | 'ageing_90'>('all');
  const [selectedVesselMail, setSelectedVesselMail] = useState<{
    vesselName: string;
    prType: 'critical' | 'ageing_90';
  } | null>(null);

  const allRequisitionsQuery = useQuery({
    queryKey: ['all-requisitions-dataset'],
    queryFn: () =>
      api.get<PaginatedResult<PendingItem>>('/pending-items?stage=Requisition&page=1&page_size=5000'),
    enabled: activeView === 'items' && stage === 'Requisition',
    staleTime: 60_000,
  });

  const reqAllItems = allRequisitionsQuery.data?.items ?? [];
  const reqCriticalItems = useMemo(() => reqAllItems.filter(isCriticalPr), [reqAllItems]);
  const reqAgeing90Items = useMemo(() => reqAllItems.filter(isAgeing90Pr), [reqAllItems]);

  const isCriticalTab = stage === 'Requisition' && prTab === 'critical';
  const isAgeing90Tab = stage === 'Requisition' && prTab === 'ageing_90';
  const isSpecialBucket = ownerRoleFilter === 'Disputed' || ownerRoleFilter === 'Open PO';
  const activePrList = reqAgeing90Items;

  const filteredReviewPrs = useMemo(() => {
    const filtered = activePrList.filter((item) => {
      if (ownerRoleFilter !== 'ALL' && item.ownerRole !== ownerRoleFilter) {
        return false;
      }
      if (filters.vesselName.length > 0 && item.vesselName && !filters.vesselName.includes(item.vesselName)) {
        return false;
      }
      if (filters.ownerName.length > 0 && item.ownerName && !filters.ownerName.includes(item.ownerName)) {
        return false;
      }
      if (filters.search) {
        const q = filters.search.trim().toLowerCase();
        const matchRef = (item.referenceNo || '').toLowerCase().includes(q);
        const matchTitle = (item.title || '').toLowerCase().includes(q);
        const matchVessel = (item.vesselName || '').toLowerCase().includes(q);
        const matchOwner = (item.ownerName || '').toLowerCase().includes(q);
        const matchDept = (item.department || item.reqCategory || '').toLowerCase().includes(q);
        if (!matchRef && !matchTitle && !matchVessel && !matchOwner && !matchDept) {
          return false;
        }
      }
      return true;
    });

    if (!sortBy) return filtered;
    const dir = sortDir === 'asc' ? 1 : -1;
    return [...filtered].sort((a, b) => {
      if (sortBy === 'ageingDays') {
        return ((a.ageingDays ?? -1) - (b.ageingDays ?? -1)) * dir;
      }
      if (sortBy === 'referenceDate') {
        return (a.referenceDate || '').localeCompare(b.referenceDate || '') * dir;
      }
      const av = (a[sortBy] || '').toString().toLowerCase();
      const bv = (b[sortBy] || '').toString().toLowerCase();
      return av.localeCompare(bv) * dir;
    });
  }, [activePrList, ownerRoleFilter, filters, sortBy, sortDir]);

  const affectedVesselsCount = useMemo(() => {
    return new Set(
      filteredReviewPrs.map((x) => (x.vesselName || 'UNKNOWN VESSEL').trim().toUpperCase())
    ).size;
  }, [filteredReviewPrs]);

  const allOverdueFleetPrs = reqAgeing90Items;

  const fleetVesselStats = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const item of allOverdueFleetPrs) {
      const v = (item.vesselName || 'UNKNOWN').trim().toUpperCase();
      counts[v] = (counts[v] || 0) + 1;
    }
    return Object.entries(counts).sort((a, b) => b[1] - a[1]);
  }, [allOverdueFleetPrs]);

  const maxFleetAgeing = useMemo(() => {
    return Math.max(...filteredReviewPrs.map((x) => x.ageingDays ?? 0), 0);
  }, [filteredReviewPrs]);

  const criticalOverdueCount = useMemo(() => {
    return filteredReviewPrs.filter((x) => x.critical).length;
  }, [filteredReviewPrs]);

  function handleDrillDown(
    targetStage: Stage | null,
    targetRole: 'TSI' | 'TA',
    targetOwner?: string,
    targetVessel?: string
  ) {
    if (targetStage) {
      setStage(targetStage);
    }
    setOwnerRoleFilter(targetRole);
    setFilters({
      search: '',
      vesselName: targetVessel ? [targetVessel] : [],
      ownerName: targetOwner ? [targetOwner] : [],
      ageingBracket: '',
    });
    setPage(1);
    setActiveView('items');
  }

  function selectStage(next: Stage) {
    setStage(next);
    setPage(1);
    if (next !== 'Requisition') {
      setPrTab('all');
    }
    // Disputed only exists on Invoice, Open PO only on Purchase Order — reset away from either so
    // a stale selection doesn't silently carry over to a stage where its pill isn't even shown.
    if ((ownerRoleFilter === 'Disputed' && next !== 'Invoice') || (ownerRoleFilter === 'Open PO' && next !== 'Purchase Order')) {
      setOwnerRoleFilter('ALL');
    }
  }

  function selectPrTab(next: 'all' | 'critical' | 'ageing_90') {
    setPrTab(next);
    setPage(1);
    if (next === 'ageing_90' && filters.ageingBracket) {
      setFilters((prev) => ({ ...prev, ageingBracket: '' }));
    }
  }

  function selectRoleFilter(next: OwnerRoleFilter) {
    setOwnerRoleFilter(next);
    setPage(1);
  }

  function updateFilters(patch: Partial<PendingItemFilters>) {
    setPage(1);
    setFilters((prev) => ({ ...prev, ...patch }));
  }

  function clearAllFilters() {
    setPage(1);
    setFilters(DEFAULT_FILTERS);
  }

  function handleSort(column: SortColumn) {
    if (sortBy === column) {
      if (sortDir === 'asc') {
        setSortDir('desc');
      } else {
        setSortBy(null);
        setSortDir('desc');
      }
    } else {
      setSortBy(column);
      setSortDir('asc');
    }
    setPage(1);
  }

  const filterOptionsQuery = useQuery({
    queryKey: ['pending-items-filter-options'],
    queryFn: () => api.get<PendingItemsFilterOptions>('/pending-items/filter-options'),
  });

  const stageSummaryQuery = useQuery({
    queryKey: ['pending-items-stage-summary', stage, prTab],
    queryFn: () => {
      const params = new URLSearchParams({ stage });
      if (stage === 'Requisition' && prTab === 'critical') {
        params.set('critical', 'true');
      } else if (stage === 'Requisition' && prTab === 'ageing_90') {
        params.set('ageing_90', 'true');
      }
      return api.get<PendingStageSummaryResponse>(`/pending-items/stage-summary?${params.toString()}`);
    },
    placeholderData: keepPreviousData,
    enabled: activeView === 'items' && !isSpecialBucket,
  });

  const countsQuery = useQuery({
    queryKey: ['pending-items-counts', filters, isCriticalTab],
    queryFn: () => {
      const params = new URLSearchParams();
      if (filters.search) params.set('search', filters.search);
      filters.vesselName.forEach((v) => params.append('vessel_name', v));
      filters.ownerName.forEach((v) => params.append('owner_name', v));
      if (filters.ageingBracket) params.set('ageing_bracket', filters.ageingBracket);
      if (isCriticalTab) params.set('critical', 'true');
      return api.get<PendingItemsCountEntry[]>(`/pending-items/counts?${params.toString()}`);
    },
    placeholderData: keepPreviousData,
  });

  function countFor(s: Stage, role: 'TSI' | 'TA' | 'Disputed' | 'Open PO'): number {
    return countsQuery.data?.find((c) => c.stage === s && c.ownerRole === role)?.count ?? 0;
  }

  function stageTotal(s: Stage): number {
    return countFor(s, 'TSI') + countFor(s, 'TA');
  }

  const effectivePage = isSpecialBucket ? page : 1;
  const effectivePageSize = isSpecialBucket ? pageSize : 5000;

  const itemsQuery = useQuery({
    queryKey: ['pending-items', stage, ownerRoleFilter, filters, sortBy, sortDir, effectivePage, effectivePageSize, isCriticalTab],
    queryFn: () =>
      api.get<PaginatedResult<PendingItem>>(
        `/pending-items?${buildQueryParams(stage, ownerRoleFilter, filters, sortBy, sortDir, effectivePage, effectivePageSize, isCriticalTab ? true : null).toString()}`
      ),
    placeholderData: keepPreviousData,
    enabled: activeView === 'items' && !isAgeing90Tab,
  });

  const totalPages = itemsQuery.data ? Math.max(1, Math.ceil(itemsQuery.data.total / pageSize)) : 1;

  async function handleExport() {
    setExportError(null);
    setIsExporting(true);
    try {
      const params = buildQueryParams(stage, ownerRoleFilter, filters, sortBy, sortDir, 1, 5000, isCriticalTab ? true : null);
      params.delete('page');
      params.delete('page_size');
      const { blob, filename } = await api.getBlob(`/pending-items/export?${params.toString()}`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      const rolePrefix = ownerRoleFilter !== 'ALL' ? `${ownerRoleFilter}_` : 'All_';
      const critPrefix = isCriticalTab ? 'Critical_' : '';
      link.download = filename ?? `${critPrefix}${stage.replace(/\s+/g, '_')}_${rolePrefix}Pending_Ageing.xlsx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setExportError(err instanceof ApiError ? err.message : 'Failed to export.');
    } finally {
      setIsExporting(false);
    }
  }

  const vesselOptions = (filterOptionsQuery.data?.vesselName ?? []).map((v) => ({ value: v, label: v }));
  const ownerNameOptions = (filterOptionsQuery.data?.ownerName ?? []).map((v) => ({ value: v, label: v }));

  const hasAnyActiveFilter =
    filters.search !== '' ||
    filters.vesselName.length > 0 ||
    filters.ownerName.length > 0 ||
    filters.ageingBracket !== '';

  function sortIndicator(column: SortColumn) {
    if (sortBy !== column) return null;
    return <span className="sort-indicator">{sortDir === 'asc' ? '▲' : '▼'}</span>;
  }

  const stageSummaryData = stageSummaryQuery.data;

  function stageOverviewLabel(role: 'TSI' | 'TA'): string {
    const rolePrefix = roleLabel(role);
    if (stage === 'Requisition') {
      if (prTab === 'critical') return `${rolePrefix} — Critical PRs`;
      if (prTab === 'ageing_90') return `${rolePrefix} — 90+ Days Overdue PRs`;
      return `${rolePrefix} — Requisitions`;
    }
    if (stage === 'Purchase Order') {
      return `${rolePrefix} — Purchase Orders`;
    }
    return `${rolePrefix} — Invoices`;
  }

  const displayedItems = isAgeing90Tab ? filteredReviewPrs : (itemsQuery.data?.items ?? []);
  const isTableLoading = isAgeing90Tab
    ? allRequisitionsQuery.isLoading || (stageSummaryQuery.isLoading && !stageSummaryData)
    : (itemsQuery.isLoading && !itemsQuery.data) || (!isSpecialBucket && stageSummaryQuery.isLoading && !stageSummaryData);
  const isTableError = isAgeing90Tab
    ? allRequisitionsQuery.isError || stageSummaryQuery.isError
    : itemsQuery.isError || (!isSpecialBucket && stageSummaryQuery.isError);

  const totalForCurrentStage = stageTotal(stage);
  const tsiForCurrentStage = countFor(stage, 'TSI');
  const taForCurrentStage = countFor(stage, 'TA');
  const disputedForCurrentStage = countFor(stage, 'Disputed');
  const openPoForCurrentStage = countFor(stage, 'Open PO');

  const activeRoleLabel =
    ownerRoleFilter === 'ALL'
      ? 'All Roles'
      : ownerRoleFilter === 'TSI'
        ? `${roleLabel('TSI')} Pending`
        : ownerRoleFilter === 'TA'
          ? `${roleLabel('TA')} Pending`
          : ownerRoleFilter === 'Open PO'
            ? 'Open POs'
            : 'Disputed';

  return (
    <div className="tracker-page pending-items-page">
      <div className="tracker-page-header">
        <div className="tracker-page-header-left">
          <h1 className="tracker-page-title">
            {activeView === 'dashboard'
              ? `${roleLabel('TSI')} / ${roleLabel('TA')} Pending Dashboard`
              : activeView === 'vendorPayment'
                ? 'Vendor Payment'
                : `${roleLabel('TSI')} / ${roleLabel('TA')} Pending Items`}
          </h1>
          <div className="tracker-view-tabs" role="tablist" aria-label="Pending view mode">
            <button
              type="button"
              role="tab"
              aria-selected={activeView === 'dashboard'}
              className={`tracker-view-tab ${activeView === 'dashboard' ? 'active' : ''}`}
              onClick={() => setActiveView('dashboard')}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="3" width="7" height="9" rx="1.5" />
                <rect x="14" y="3" width="7" height="5" rx="1.5" />
                <rect x="14" y="12" width="7" height="9" rx="1.5" />
                <rect x="3" y="16" width="7" height="5" rx="1.5" />
              </svg>
              <span>Dashboard</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeView === 'items'}
              className={`tracker-view-tab ${activeView === 'items' ? 'active' : ''}`}
              onClick={() => setActiveView('items')}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <line x1="3" y1="10" x2="21" y2="10" />
                <line x1="9" y1="4" x2="9" y2="20" />
              </svg>
              <span>Detailed Items</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeView === 'vendorPayment'}
              className={`tracker-view-tab ${activeView === 'vendorPayment' ? 'active' : ''}`}
              onClick={() => setActiveView('vendorPayment')}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
                <line x1="12" y1="1" x2="12" y2="23" />
                <path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6" />
              </svg>
              <span>Vendor Payment</span>
            </button>
          </div>
        </div>

        {activeView === 'items' && (
          <div className="tracker-page-count">
            <span className="count-number">
              {stage === 'Requisition' && prTab === 'ageing_90'
                ? filteredReviewPrs.length
                : itemsQuery.data?.total ?? 0}
            </span>
            <span className="count-label">
              {stage === 'Requisition' && prTab === 'critical'
                ? `Critical PRs · ${activeRoleLabel}`
                : stage === 'Requisition' && prTab === 'ageing_90'
                  ? `90+ Days PRs · ${activeRoleLabel}`
                  : `${stage} · ${activeRoleLabel}`}
            </span>
          </div>
        )}
      </div>

      {activeView === 'dashboard' ? (
        <PendingDashboardPage onDrillDown={handleDrillDown} />
      ) : activeView === 'vendorPayment' ? (
        <VendorPaymentPage />
      ) : (
        <>
          {/* Top stage tabs */}
          <div className="pending-stage-tabs" role="tablist" aria-label="Pending item stages">
        {STAGES.map((s) => (
          <button
            key={s}
            type="button"
            role="tab"
            aria-selected={stage === s}
            className={`pending-stage-tab ${stage === s ? 'active' : ''}`}
            onClick={() => selectStage(s)}
          >
            <StageIcon stage={s} />
            <span className="pending-stage-tab-label">{s}</span>
            <span className="pending-tab-count">{stageTotal(s)}</span>
          </button>
        ))}
      </div>

      {/* Requisition Specific 3-Tabs */}
      {stage === 'Requisition' && (
        <div className="pending-pr-tabs-bar">
          <button
            type="button"
            className={`pending-pr-tab-btn ${prTab === 'all' ? 'active' : ''}`}
            onClick={() => selectPrTab('all')}
          >
            <ListIcon />
            <span>All Pending PRs</span>
            <span className="pending-pr-tab-count">{reqAllItems.length}</span>
          </button>
          <button
            type="button"
            className={`pending-pr-tab-btn ${prTab === 'critical' ? 'active' : ''}`}
            onClick={() => selectPrTab('critical')}
          >
            <FlameIcon />
            <span>Critical PRs</span>
            <span className="pending-pr-tab-count badge-critical">{reqCriticalItems.length}</span>
          </button>
          <button
            type="button"
            className={`pending-pr-tab-btn ${prTab === 'ageing_90' ? 'active' : ''}`}
            onClick={() => selectPrTab('ageing_90')}
          >
            <ClockIcon />
            <span>90+ Days Ageing PRs</span>
            <span className="pending-pr-tab-count badge-ageing">{reqAgeing90Items.length}</span>
          </button>
        </div>
      )}

      {/* Success Notification Banner */}
      {mailSuccessMessage && (
        <div className="pending-mail-success-toast">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14" />
              <polyline points="22 4 12 14.01 9 11.01" />
            </svg>
            <span>{mailSuccessMessage}</span>
          </div>
          <button
            type="button"
            className="pending-mail-toast-close"
            onClick={() => setMailSuccessMessage(null)}
            aria-label="Close notification"
          >
            ×
          </button>
        </div>
      )}

      {/* Sub-tabs row: All Pending / TSI Pending / TA Pending */}
      <div className="pending-subnav-row">
        <div className="pending-role-pills">
          <button
            type="button"
            className={`pending-role-pill pending-role-pill-all ${ownerRoleFilter === 'ALL' ? 'active' : ''}`}
            onClick={() => selectRoleFilter('ALL')}
          >
            All Pending
            <span className="pending-role-pill-count">
              {stage === 'Requisition' && prTab === 'ageing_90'
                ? activePrList.length
                : totalForCurrentStage}
            </span>
          </button>
          <button
            type="button"
            className={`pending-role-pill pending-role-pill-tsi ${ownerRoleFilter === 'TSI' ? 'active' : ''}`}
            onClick={() => selectRoleFilter('TSI')}
          >
            {roleLabel('TSI')} Pending
            <span className="pending-role-pill-count">
              {stage === 'Requisition' && prTab === 'ageing_90'
                ? activePrList.filter((x) => x.ownerRole === 'TSI').length
                : tsiForCurrentStage}
            </span>
          </button>
          <button
            type="button"
            className={`pending-role-pill pending-role-pill-ta ${ownerRoleFilter === 'TA' ? 'active' : ''}`}
            onClick={() => selectRoleFilter('TA')}
          >
            {roleLabel('TA')} Pending
            <span className="pending-role-pill-count">
              {stage === 'Requisition' && prTab === 'ageing_90'
                ? activePrList.filter((x) => x.ownerRole === 'TA').length
                : taForCurrentStage}
            </span>
          </button>
          {stage === 'Invoice' && (
            <button
              type="button"
              className={`pending-role-pill pending-role-pill-disputed ${ownerRoleFilter === 'Disputed' ? 'active' : ''}`}
              onClick={() => selectRoleFilter('Disputed')}
            >
              Disputed
              <span className="pending-role-pill-count">{disputedForCurrentStage}</span>
            </button>
          )}
          {stage === 'Purchase Order' && (
            <button
              type="button"
              className={`pending-role-pill pending-role-pill-openpo ${ownerRoleFilter === 'Open PO' ? 'active' : ''}`}
              onClick={() => selectRoleFilter('Open PO')}
            >
              Open PO
              <span className="pending-role-pill-count">{openPoForCurrentStage}</span>
            </button>
          )}
        </div>

        {!isSpecialBucket && (
          <div className="pending-breakdown-meta">
            <span className="pending-breakdown-hint">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
              Click any vessel row or count badge to view its detailed items inline
            </span>
          </div>
        )}
      </div>

      {/* Executive Summary & KPI Header + Quick Vessel Bar for 90+ Days PRs */}
      {isAgeing90Tab && (
        <>
          <div className="overdue-fleet-summary-card">
            <div className="overdue-fleet-summary-header">
              <div className="overdue-fleet-header-icon">
                <ClockIcon />
              </div>
              <div className="overdue-fleet-header-text">
                <h3 className="overdue-fleet-header-title">90+ Days Overdue Requisitions Review</h3>
                <p className="overdue-fleet-header-desc">
                  Fleet-wide review for purchase requisitions pending over 90 days. Dispatch technical review emails to superintendents and Masters to advise cancellation of requisitions no longer required on board.
                </p>
              </div>
            </div>

            <div className="overdue-fleet-kpis-grid">
              <div className="overdue-kpi-card kpi-total">
                <div className="overdue-kpi-icon-wrap icon-amber">
                  <ClockIcon />
                </div>
                <div className="overdue-kpi-info">
                  <span className="overdue-kpi-value">{filteredReviewPrs.length}</span>
                  <span className="overdue-kpi-title">Overdue PRs</span>
                </div>
                <span className="overdue-kpi-badge badge-amber">Scope</span>
              </div>

              <div className="overdue-kpi-card kpi-vessels">
                <div className="overdue-kpi-icon-wrap icon-blue">
                  <ShipIcon />
                </div>
                <div className="overdue-kpi-info">
                  <span className="overdue-kpi-value">{affectedVesselsCount}</span>
                  <span className="overdue-kpi-title">Vessels Affected</span>
                </div>
                <span className="overdue-kpi-badge badge-blue">Fleet</span>
              </div>

              <div className="overdue-kpi-card kpi-critical">
                <div className="overdue-kpi-icon-wrap icon-red">
                  <FlameIcon />
                </div>
                <div className="overdue-kpi-info">
                  <span className="overdue-kpi-value">{criticalOverdueCount}</span>
                  <span className="overdue-kpi-title">Critical Priority</span>
                </div>
                <span className={`overdue-kpi-badge ${criticalOverdueCount > 0 ? 'badge-red' : 'badge-slate'}`}>
                  {criticalOverdueCount > 0 ? 'Urgent' : 'Normal'}
                </span>
              </div>

              <div className="overdue-kpi-card kpi-max-age">
                <div className="overdue-kpi-icon-wrap icon-indigo">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                    <circle cx="12" cy="12" r="10" />
                    <polyline points="12 6 12 12 14 14" />
                    <path d="M12 2v2" />
                  </svg>
                </div>
                <div className="overdue-kpi-info">
                  <span className="overdue-kpi-value">{maxFleetAgeing}d</span>
                  <span className="overdue-kpi-title">Max Ageing</span>
                </div>
                <span className="overdue-kpi-badge badge-indigo">Peak</span>
              </div>
            </div>
          </div>

          {/* Quick Vessel Filter Navigation */}
          {fleetVesselStats.length > 1 && (
            <div className="overdue-vessel-quick-bar">
              <span className="overdue-vessel-quick-label">Fleet Vessels:</span>
              <button
                type="button"
                className={`overdue-vessel-pill ${filters.vesselName.length === 0 ? 'active' : ''}`}
                onClick={() => updateFilters({ vesselName: [] })}
              >
                <span>All Vessels</span>
                <span className="overdue-vessel-pill-badge">{allOverdueFleetPrs.length}</span>
              </button>
              {fleetVesselStats.map(([vName, count]) => {
                const isActive = filters.vesselName.includes(vName);
                return (
                  <button
                    key={vName}
                    type="button"
                    className={`overdue-vessel-pill ${isActive ? 'active' : ''}`}
                    onClick={() => updateFilters({ vesselName: isActive ? [] : [vName] })}
                  >
                    <ShipIcon />
                    <span>{vName}</span>
                    <span className="overdue-vessel-pill-badge">{count}</span>
                  </button>
                );
              })}
            </div>
          )}

        </>
      )}

      {/* Toolbar */}
      <div className="tracker-toolbar">
        <div className="tracker-search-wrap">
          <SearchIcon />
          <input
            type="search"
            placeholder={
              isAgeing90Tab
                ? 'Search PR no., vessel, equipment, owner…'
                : stage === 'Requisition'
                  ? 'Search PR no., vessel, title, owner…'
                  : stage === 'Purchase Order'
                    ? 'Search PO no., vessel, vendor, title, owner…'
                    : 'Search invoice no., vessel, vendor, owner…'
            }
            value={filters.search}
            onChange={(e) => updateFilters({ search: e.target.value })}
          />
        </div>

        <MultiSelectDropdown
          label="All vessels"
          values={filters.vesselName}
          options={vesselOptions}
          onChange={(vals) => updateFilters({ vesselName: vals })}
        />

        <Dropdown
          label="All owners"
          value={filters.ownerName[0] || ''}
          options={ownerNameOptions}
          onChange={(val) => updateFilters({ ownerName: val ? [val] : [] })}
        />

        {!isAgeing90Tab && (
          <Dropdown
            label="All Ageing"
            value={filters.ageingBracket}
            options={AGEING_OPTIONS}
            onChange={(val) => updateFilters({ ageingBracket: val })}
          />
        )}

        <div className="tracker-toolbar-spacer" />

        {!isAgeing90Tab && (
          <>
            {!isSpecialBucket && (
              <button
                type="button"
                className="btn-tracker-action btn-pending-mail-trigger"
                onClick={() => setIsMailModalOpen(true)}
                title={`Preview and send summary email to ${activeRoleLabel}`}
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="2" y="4" width="20" height="16" rx="2" />
                  <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
                </svg>
                <span>
                  {ownerRoleFilter === 'ALL'
                    ? `Email All (${roleLabel('TSI')} & ${roleLabel('TA')})`
                    : ownerRoleFilter === 'TSI'
                      ? `Email ${roleLabel('TSI')} Summary`
                      : `Email ${roleLabel('TA')} Summary`}
                </span>
              </button>
            )}

            <button
              className="btn-tracker-action btn-tracker-secondary"
              onClick={handleExport}
              disabled={isExporting}
              title={`Export ${stage} (${activeRoleLabel}) ageing matrix with clickable drill-down detail sheets to Excel`}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
              {isExporting ? 'Exporting…' : 'Export to Excel'}
            </button>
          </>
        )}
      </div>

          {/* Active filters bar */}
          {hasAnyActiveFilter && (
            <div className="pending-active-filters-bar">
              <span className="pending-active-filters-label">Active Filters:</span>

              {filters.search && (
                <span className="pending-filter-chip">
                  Search: &quot;{filters.search}&quot;
                  <button
                    type="button"
                    className="pending-filter-chip-remove"
                    onClick={() => updateFilters({ search: '' })}
                    aria-label="Remove search filter"
                  >
                    ×
                  </button>
                </span>
              )}

              {filters.vesselName.map((v) => (
                <span key={v} className="pending-filter-chip">
                  Vessel: {v}
                  <button
                    type="button"
                    className="pending-filter-chip-remove"
                    onClick={() => updateFilters({ vesselName: filters.vesselName.filter((x) => x !== v) })}
                    aria-label={`Remove ${v} filter`}
                  >
                    ×
                  </button>
                </span>
              ))}

              {filters.ownerName.map((o) => (
                <span key={o} className="pending-filter-chip">
                  Owner: {o}
                  <button
                    type="button"
                    className="pending-filter-chip-remove"
                    onClick={() => updateFilters({ ownerName: filters.ownerName.filter((x) => x !== o) })}
                    aria-label={`Remove ${o} filter`}
                  >
                    ×
                  </button>
                </span>
              ))}

              {filters.ageingBracket && (
                <span className="pending-filter-chip">
                  Ageing: {filters.ageingBracket}
                  <button
                    type="button"
                    className="pending-filter-chip-remove"
                    onClick={() => updateFilters({ ageingBracket: '' })}
                    aria-label="Remove ageing filter"
                  >
                    ×
                  </button>
                </span>
              )}

              <button type="button" className="pending-reset-all-btn" onClick={clearAllFilters}>
                Reset all
              </button>
            </div>
          )}

          {exportError && (
            <div className="tracker-export-error">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
              {exportError}
            </div>
          )}

          {isSpecialBucket ? (
            itemsQuery.isLoading ? (
              <div className="tracker-table-card">
              <div className="tracker-loading">
                <div className="tracker-loading-spinner" />
                <div>Loading pending items…</div>
              </div>
            </div>
          ) : itemsQuery.isError ? (
            <div className="tracker-table-card">
              <div className="tracker-error">Failed to load pending items.</div>
            </div>
          ) : (
            <>
              <div className="tracker-table-shell">
                <div className="pending-items-scroll">
                  <table
                    className={`data-table pending-items-table${
                      stage === 'Purchase Order' && ownerRoleFilter === 'Open PO' ? ' open-po-table' : ''
                    }`}
                  >
                    {stage === 'Requisition' ? (
                      <>
                        <colgroup>
                          <col style={{ width: 180 }} />
                          <col style={{ width: 250 }} />
                          <col style={{ width: 160 }} />
                          <col style={{ width: 140 }} />
                          <col style={{ width: 130 }} />
                          <col style={{ width: 110 }} />
                          <col style={{ width: 120 }} />
                        </colgroup>
                        <thead>
                          <tr>
                            <th onClick={() => handleSort('referenceNo')}>PR Reference No. {sortIndicator('referenceNo')}</th>
                            <th onClick={() => handleSort('title')}>Title / Description {sortIndicator('title')}</th>
                            <th onClick={() => handleSort('vesselName')}>Vessel {sortIndicator('vesselName')}</th>
                            <th onClick={() => handleSort('status')}>Status {sortIndicator('status')}</th>
                            <th onClick={() => handleSort('ownerName')}>Owner {sortIndicator('ownerName')}</th>
                            <th onClick={() => handleSort('ageingDays')}>Ageing {sortIndicator('ageingDays')}</th>
                            <th onClick={() => handleSort('referenceDate')}>Date {sortIndicator('referenceDate')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(itemsQuery.data?.items ?? []).map((item, idx) => (
                            <tr key={`${item.referenceNo}-${idx}`}>
                              <td className="pr-reference-no-cell">{item.referenceNo ?? '—'}</td>
                              <td className="pr-title-cell" title={item.title ?? ''}>{item.title ?? '—'}</td>
                              <td className="vessel-name-cell">{item.vesselName ?? '—'}</td>
                              <td>{renderStatusPill(stage, item.status, item.ownerRole, { disputedBy: item.disputedBy, disputedAt: item.disputedAt, disputedRemarks: item.disputedRemarks })}</td>
                              <td className="owner-cell">
                                <span className={`owner-role-badge-text ${item.ownerRole === 'TSI' ? 'role-tsi' : item.ownerRole === 'TA' ? 'role-ta' : item.ownerRole === 'Open PO' ? 'role-openpo' : 'role-disputed'}`}>{roleLabel(item.ownerRole)}</span>
                                {item.ownerName ?? '—'}
                              </td>
                              <td>
                                <span className={`ageing-chip ${getAgeingClass(item.ageingDays)}`}>
                                  {item.ageingDays !== null ? `${item.ageingDays}d` : '—'}
                                </span>
                              </td>
                              <td className="date-cell">{formatDisplayDate(item.referenceDate)}</td>
                            </tr>
                          ))}
                          {itemsQuery.data && itemsQuery.data.items.length === 0 && (
                            <tr>
                              <td colSpan={7} className="pending-items-empty">
                                No requisition items match the current filters.
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </>
                    ) : stage === 'Purchase Order' ? (
                      <>
                        <colgroup>
                          <col style={{ width: 170 }} />
                          <col style={{ width: 220 }} />
                          <col style={{ width: 150 }} />
                          <col style={{ width: 190 }} />
                          {ownerRoleFilter === 'Open PO' && <col style={{ width: 125 }} />}
                          {ownerRoleFilter === 'Open PO' && <col style={{ width: 152 }} />}
                          {ownerRoleFilter === 'Open PO' && <col style={{ width: 152 }} />}
                          {ownerRoleFilter === 'Open PO' && <col style={{ width: 152 }} />}
                          <col style={{ width: 155 }} />
                          <col style={{ width: 140 }} />
                          <col style={{ width: 100 }} />
                          <col style={{ width: 115 }} />
                        </colgroup>
                        <thead>
                          <tr>
                            <th onClick={() => handleSort('referenceNo')}>PO Number {sortIndicator('referenceNo')}</th>
                            <th onClick={() => handleSort('title')}>Title / Description {sortIndicator('title')}</th>
                            <th onClick={() => handleSort('vesselName')}>Vessel {sortIndicator('vesselName')}</th>
                            <th onClick={() => handleSort('vendor')}>Vendor {sortIndicator('vendor')}</th>
                            {ownerRoleFilter === 'Open PO' && <th>Invoice Present</th>}
                            {ownerRoleFilter === 'Open PO' && <th>PO Amount</th>}
                            {ownerRoleFilter === 'Open PO' && <th>Invoice Amount</th>}
                            {ownerRoleFilter === 'Open PO' && <th>Difference</th>}
                            <th onClick={() => handleSort('status')}>Status {sortIndicator('status')}</th>
                            <th onClick={() => handleSort('ownerName')}>Owner {sortIndicator('ownerName')}</th>
                            <th onClick={() => handleSort('ageingDays')}>Ageing {sortIndicator('ageingDays')}</th>
                            <th onClick={() => handleSort('referenceDate')}>Date {sortIndicator('referenceDate')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(itemsQuery.data?.items ?? []).map((item, idx) => (
                            <tr key={`${item.referenceNo}-${idx}`}>
                              <td className="pr-reference-no-cell">{item.referenceNo ?? '—'}</td>
                              <td className="pr-title-cell" title={item.title ?? ''}>{item.title ?? '—'}</td>
                              <td className="vessel-name-cell">{item.vesselName ?? '—'}</td>
                              <td>{item.vendor ?? '—'}</td>
                              {ownerRoleFilter === 'Open PO' && (
                                <td>
                                  <span className={`invoice-present-pill ${item.invoicePresent ? 'invoice-present-yes' : 'invoice-present-no'}`}>
                                    {item.invoicePresent ? `Yes${item.invoiceCount && item.invoiceCount > 1 ? ` (${item.invoiceCount})` : ''}` : 'No'}
                                  </span>
                                </td>
                              )}
                              {ownerRoleFilter === 'Open PO' && (
                                <td className="amount-cell">{renderAmountCell(item.poAmount, item.poCurrency, 'po')}</td>
                              )}
                              {ownerRoleFilter === 'Open PO' && (
                                <td className="amount-cell">
                                  {item.invoicePresent
                                    ? renderAmountCell(item.invoiceAmount, item.invoiceCurrency, 'invoice')
                                    : <span className="amount-empty">—</span>}
                                </td>
                              )}
                              {ownerRoleFilter === 'Open PO' && (
                                <td className="amount-cell">
                                  {renderAmountCell(item.amountDifference, item.poCurrency, 'diff')}
                                </td>
                              )}
                              <td>{renderStatusPill(stage, item.status, item.ownerRole, { disputedBy: item.disputedBy, disputedAt: item.disputedAt, disputedRemarks: item.disputedRemarks })}</td>
                              <td className="owner-cell">
                                <span className={`owner-role-badge-text ${item.ownerRole === 'TSI' ? 'role-tsi' : item.ownerRole === 'TA' ? 'role-ta' : item.ownerRole === 'Open PO' ? 'role-openpo' : 'role-disputed'}`}>{roleLabel(item.ownerRole)}</span>
                                {item.ownerName ?? '—'}
                              </td>
                              <td>
                                <span className={`ageing-chip ${getAgeingClass(item.ageingDays)}`}>
                                  {item.ageingDays !== null ? `${item.ageingDays}d` : '—'}
                                </span>
                              </td>
                              <td className="date-cell">{formatDisplayDate(item.referenceDate)}</td>
                            </tr>
                          ))}
                          {itemsQuery.data && itemsQuery.data.items.length === 0 && (
                            <tr>
                              <td colSpan={ownerRoleFilter === 'Open PO' ? 12 : 8} className="pending-items-empty">
                                No purchase orders match the current filters.
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </>
                    ) : (
                      <>
                        <colgroup>
                          <col style={{ width: 180 }} />
                          {ownerRoleFilter === 'Disputed' && <col style={{ width: 160 }} />}
                          <col style={{ width: 160 }} />
                          <col style={{ width: 220 }} />
                          <col style={{ width: 140 }} />
                          <col style={{ width: 130 }} />
                          <col style={{ width: 100 }} />
                          <col style={{ width: 110 }} />
                          {ownerRoleFilter === 'Disputed' && <col style={{ width: 260 }} />}
                          {ownerRoleFilter === 'Disputed' && <col style={{ width: 56 }} />}
                        </colgroup>
                        <thead>
                          <tr>
                            <th onClick={() => handleSort('referenceNo')}>
                              {ownerRoleFilter === 'Disputed' ? 'Vendor Invoice No.' : 'Invoice No.'} {sortIndicator('referenceNo')}
                            </th>
                            {ownerRoleFilter === 'Disputed' && <th title="SmartPAL's own invoice number — internal reference only, never sent to the vendor">SmartPAL Invoice No.</th>}
                            <th onClick={() => handleSort('vesselName')}>Vessel {sortIndicator('vesselName')}</th>
                            <th onClick={() => handleSort('vendor')}>Vendor {sortIndicator('vendor')}</th>
                            <th onClick={() => handleSort('status')}>Status {sortIndicator('status')}</th>
                            <th onClick={() => handleSort('ownerName')}>Owner {sortIndicator('ownerName')}</th>
                            <th onClick={() => handleSort('ageingDays')}>Ageing {sortIndicator('ageingDays')}</th>
                            <th onClick={() => handleSort('referenceDate')}>Date {sortIndicator('referenceDate')}</th>
                            {ownerRoleFilter === 'Disputed' && <th>Dispute Details</th>}
                            {ownerRoleFilter === 'Disputed' && <th style={{ textAlign: 'center' }}>Mail</th>}
                          </tr>
                        </thead>
                        <tbody>
                          {(itemsQuery.data?.items ?? []).map((item, idx) => (
                            <tr key={`${item.referenceNo}-${idx}`}>
                              <td className="pr-reference-no-cell">
                                {ownerRoleFilter === 'Disputed' ? item.vendorInvoiceNo ?? item.referenceNo ?? '—' : item.referenceNo ?? '—'}
                              </td>
                              {ownerRoleFilter === 'Disputed' && (
                                <td className="pr-reference-no-cell smartpal-invoice-no-cell">{item.referenceNo ?? '—'}</td>
                              )}
                              <td className="vessel-name-cell">{item.vesselName ?? '—'}</td>
                              <td>{item.vendor ?? '—'}</td>
                              <td>{renderStatusPill(stage, item.status, item.ownerRole, { disputedBy: item.disputedBy, disputedAt: item.disputedAt, disputedRemarks: item.disputedRemarks })}</td>
                              <td className="owner-cell">
                                <span className={`owner-role-badge-text ${item.ownerRole === 'TSI' ? 'role-tsi' : item.ownerRole === 'TA' ? 'role-ta' : item.ownerRole === 'Open PO' ? 'role-openpo' : 'role-disputed'}`}>{roleLabel(item.ownerRole)}</span>
                                {item.ownerName ?? '—'}
                              </td>
                              <td>
                                <span className={`ageing-chip ${getAgeingClass(item.ageingDays)}`}>
                                  {item.ageingDays !== null ? `${item.ageingDays}d` : '—'}
                                </span>
                              </td>
                              <td className="date-cell">{formatDisplayDate(item.referenceDate)}</td>
                              {ownerRoleFilter === 'Disputed' && (
                                <td className="dispute-details-cell">
                                  {item.disputedBy || item.disputedRemarks ? (
                                    <>
                                      {item.disputedBy && (
                                        <div className="dispute-detail-by">
                                          {item.disputedBy}
                                          {item.disputedAt ? ` · ${formatDisplayDate(item.disputedAt)}` : ''}
                                        </div>
                                      )}
                                      {item.disputedRemarks && <div className="dispute-detail-remarks">{item.disputedRemarks}</div>}
                                    </>
                                  ) : (
                                    '—'
                                  )}
                                </td>
                              )}
                              {ownerRoleFilter === 'Disputed' && (
                                <td style={{ textAlign: 'center' }}>
                                  <button
                                    type="button"
                                    className="dispute-mail-icon-btn"
                                    title={`Email vendor about ${item.referenceNo ?? 'this invoice'}'s dispute`}
                                    onClick={() => item.referenceNo && setDisputeMailInvoiceNo(item.referenceNo)}
                                    disabled={!item.referenceNo}
                                  >
                                    <MailIcon />
                                  </button>
                                </td>
                              )}
                            </tr>
                          ))}
                          {itemsQuery.data && itemsQuery.data.items.length === 0 && (
                            <tr>
                              <td colSpan={ownerRoleFilter === 'Disputed' ? 10 : 7} className="pending-items-empty">
                                No invoices match the current filters.
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </>
                    )}
                  </table>
                </div>
              </div>

              <PaginationBar
                page={page}
                totalPages={totalPages}
                pageSize={pageSize}
                onPageChange={setPage}
                onPageSizeChange={(size) => {
                  setPageSize(size);
                  setPage(1);
                }}
                totalCount={itemsQuery.data?.total}
                totalLabel="items found"
              />
            </>
            )
          ) : (
            <div className="pending-breakdown-wrapper pending-grouped-tables-wrapper">
              {isTableLoading ? (
                <div className="tracker-table-card">
                  <div className="tracker-loading">
                    <div className="tracker-loading-spinner" />
                    <div>Loading {stage} items &amp; 5-week trend…</div>
                  </div>
                </div>
              ) : isTableError ? (
                <div className="tracker-table-card">
                  <div className="tracker-error">Failed to load pending items.</div>
                </div>
              ) : stageSummaryData ? (
                (() => {
                  const tsiItemsCount = displayedItems.filter((i) => i.ownerRole === 'TSI').length;
                  const taItemsCount = displayedItems.filter((i) => i.ownerRole === 'TA').length;

                  const showTsi =
                    tsiItemsCount > 0 &&
                    (ownerRoleFilter === 'TSI' || ownerRoleFilter === 'ALL');
                  const showTa =
                    taItemsCount > 0 &&
                    (ownerRoleFilter === 'TA' || ownerRoleFilter === 'ALL');

                  const groupedSortBy: GroupedSortColumn | null =
                    sortBy === 'vesselName' || sortBy === 'ownerName' ? null : sortBy;

                  if (!showTsi && !showTa) {
                    return (
                      <div className="pending-vessel-empty-state" style={{ margin: 0 }}>
                        <div className="pending-vessel-empty-icon">
                          <ShipIcon />
                        </div>
                        <div className="pending-vessel-empty-title">No Pending Items Found</div>
                        <div className="pending-vessel-empty-desc">
                          No {stage.toLowerCase()} records match the current filters.
                        </div>
                        {hasAnyActiveFilter && (
                          <button
                            type="button"
                            className="btn-tracker-action btn-tracker-secondary"
                            onClick={clearAllFilters}
                          >
                            Reset Filters
                          </button>
                        )}
                      </div>
                    );
                  }

                  return (
                    <div className="pending-dashboard-tables-container stage-summary-tables-container">
                      {showTsi && (
                        <PendingGroupedDetailedTable
                          title={stageOverviewLabel('TSI')}
                          role="TSI"
                          stage={stage}
                          subFilter={stageSummaryData.subFilter}
                          items={displayedItems}
                          summaryGroups={stageSummaryData.tsiGroups}
                          summaryTotals={stageSummaryData.tsiTotals}
                          weekLabels={stageSummaryData.weekLabels}
                          hasActiveItemFilter={hasAnyActiveFilter}
                          autoExpandMatches={hasAnyActiveFilter}
                          selectedAgeingBracket={filters.ageingBracket}
                          sortBy={groupedSortBy}
                          sortDir={sortDir}
                          onSort={handleSort}
                          onVesselReviewEmail={
                            isAgeing90Tab
                              ? (vName) => setSelectedVesselMail({ vesselName: vName, prType: 'ageing_90' })
                              : undefined
                          }
                        />
                      )}

                      {showTa && (
                        <PendingGroupedDetailedTable
                          title={stageOverviewLabel('TA')}
                          role="TA"
                          stage={stage}
                          subFilter={stageSummaryData.subFilter}
                          items={displayedItems}
                          summaryGroups={stageSummaryData.taGroups}
                          summaryTotals={stageSummaryData.taTotals}
                          weekLabels={stageSummaryData.weekLabels}
                          hasActiveItemFilter={hasAnyActiveFilter}
                          autoExpandMatches={hasAnyActiveFilter}
                          selectedAgeingBracket={filters.ageingBracket}
                          sortBy={groupedSortBy}
                          sortDir={sortDir}
                          onSort={handleSort}
                          onVesselReviewEmail={
                            isAgeing90Tab
                              ? (vName) => setSelectedVesselMail({ vesselName: vName, prType: 'ageing_90' })
                              : undefined
                          }
                        />
                      )}
                    </div>
                  );
                })()
              ) : null}
            </div>
          )}
        </>
      )}

      {isMailModalOpen && (
        <PendingItemsMailModal
          role={ownerRoleFilter}
          stage={stage}
          critical={isCriticalTab}
          onClose={() => setIsMailModalOpen(false)}
          onSuccess={(msg) => {
            setMailSuccessMessage(msg);
            setTimeout(() => setMailSuccessMessage(null), 8000);
          }}
        />
      )}

      {disputeMailInvoiceNo && (
        <InvoiceDisputeMailModal
          invoiceNo={disputeMailInvoiceNo}
          onClose={() => setDisputeMailInvoiceNo(null)}
          onSuccess={(msg) => {
            setMailSuccessMessage(msg);
            setTimeout(() => setMailSuccessMessage(null), 8000);
          }}
        />
      )}

      {selectedVesselMail && (
        <VesselPrMailModal
          vesselName={selectedVesselMail.vesselName}
          prType={selectedVesselMail.prType}
          role={ownerRoleFilter === 'TSI' || ownerRoleFilter === 'TA' ? ownerRoleFilter : 'ALL'}
          onClose={() => setSelectedVesselMail(null)}
          onSuccess={(msg) => {
            setMailSuccessMessage(msg);
            setSelectedVesselMail(null);
            setTimeout(() => setMailSuccessMessage(null), 8000);
          }}
        />
      )}
    </div>
  );
}
