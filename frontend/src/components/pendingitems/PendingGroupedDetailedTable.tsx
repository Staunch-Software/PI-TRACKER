import React, { useEffect, useMemo, useRef, useState } from 'react';
import type {
  PendingItem,
  PendingStageSummaryOwnerGroup,
  PendingStageSummaryTotals,
} from '../../shared';
import { roleLabel } from '../../shared';
import { getInitials, TrendTimeline } from './TrendTimeline';

export type GroupedSortColumn =
  | 'referenceNo'
  | 'title'
  | 'vendor'
  | 'status'
  | 'ageingDays'
  | 'referenceDate';

export interface GroupedFilterSelection {
  role: 'TSI' | 'TA';
  ownerName?: string;
  vesselName?: string;
  ageingBracket?: string;
}

type DrawerBracketFilter = 'ALL' | '90+ Days' | '30 to 90 Days' | 'Below 30 Days';

interface PendingGroupedDetailedTableProps {
  title: string;
  role: 'TSI' | 'TA';
  stage: 'Requisition' | 'Purchase Order' | 'Invoice';
  subFilter: 'all' | 'critical' | 'ageing_90' | string;
  items: PendingItem[];
  summaryGroups: PendingStageSummaryOwnerGroup[];
  summaryTotals: PendingStageSummaryTotals;
  weekLabels?: string[];
  hasActiveItemFilter: boolean;
  autoExpandMatches?: boolean;
  selectedAgeingBracket: string;
  sortBy: GroupedSortColumn | null;
  sortDir: 'asc' | 'desc';
  onSort: (column: GroupedSortColumn) => void;
  onVesselReviewEmail?: (vesselName: string) => void;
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

function getAgeingClass(days: number | null): string {
  if (days === null) return '';
  if (days > 90) return 'ageing-red';
  if (days >= 30) return 'ageing-yellow';
  return 'ageing-green';
}

function renderStatusPill(
  stage: 'Requisition' | 'Purchase Order' | 'Invoice',
  status: string | null,
  ownerRole: string,
  subFilter: string
) {
  const s = status || '—';
  const lower = s.toLowerCase();
  const isPending = lower.includes('pending');
  const isApproved = lower.includes('approved');

  let label = s;
  if (subFilter !== 'ageing_90') {
    if (stage === 'Requisition') {
      if (s === 'Pending') label = `Pending (${roleLabel('TSI')})`;
      else if (s === 'Approved') label = `Pending (${roleLabel('TA')})`;
    } else if (stage === 'Purchase Order') {
      if (s === 'Pending') label = `Pending (${roleLabel('TA')})`;
      else if (s === 'Approved') label = `Approved (${roleLabel('TSI')})`;
    } else if (stage === 'Invoice') {
      if (isPending) label = `Pending (${roleLabel(ownerRole)})`;
      else if (isApproved) label = `Approved (${roleLabel(ownerRole)})`;
    }
  }

  const pillClass = isPending ? 'status-pending' : isApproved ? 'status-approved' : 'status-neutral';

  return (
    <span className={`pending-status-pill ${pillClass}`}>
      <span className="status-dot" />
      {label}
    </span>
  );
}

function computeAgeingBuckets(items: PendingItem[]) {
  let above90 = 0;
  let between3090 = 0;
  let below30 = 0;
  let criticalCount = 0;
  let maxAge = 0;
  for (const item of items) {
    const age = item.ageingDays ?? 0;
    if (age > maxAge) maxAge = age;
    if (item.critical) criticalCount += 1;
    if (age > 90) above90 += 1;
    else if (age > 30) between3090 += 1;
    else below30 += 1;
  }
  return { above90, between3090, below30, total: items.length, criticalCount, maxAge };
}

function filterItemsByBracket(items: PendingItem[], bracket: DrawerBracketFilter): PendingItem[] {
  if (bracket === 'ALL') return items;
  return items.filter((item) => {
    const age = item.ageingDays ?? 0;
    if (bracket === '90+ Days') return age > 90;
    if (bracket === '30 to 90 Days') return age > 30 && age <= 90;
    return age <= 30;
  });
}

function MailIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function ChevronIcon({ open }: { open: boolean }) {
  return (
    <svg
      width="13"
      height="13"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      style={{
        transform: open ? 'rotate(90deg)' : 'rotate(0deg)',
        transition: 'transform 0.16s ease',
      }}
    >
      <polyline points="9 18 15 12 9 6" />
    </svg>
  );
}

export function PendingGroupedDetailedTable({
  title,
  role,
  stage,
  subFilter,
  items,
  summaryGroups,
  summaryTotals,
  weekLabels,
  hasActiveItemFilter,
  autoExpandMatches = false,
  selectedAgeingBracket,
  sortBy,
  sortDir,
  onSort,
  onVesselReviewEmail,
}: PendingGroupedDetailedTableProps) {
  const [expandedVessels, setExpandedVessels] = useState<Record<string, DrawerBracketFilter>>({});

  const roleColorClass = role === 'TSI' ? 'role-badge-tsi' : 'role-badge-ta';
  const isAgeing90Mode = stage === 'Requisition' && subFilter === 'ageing_90';

  // Reset manual expansions when switching stage/subFilter, or auto-open matching vessels on search/drilldown
  useEffect(() => {
    setExpandedVessels({});
  }, [stage, subFilter, role]);

  const groupedData = useMemo(() => {
    const itemsByOwnerVessel = new Map<string, Map<string, PendingItem[]>>();
    for (const item of items) {
      if ((item.ownerRole || '').toUpperCase() !== role) continue;
      const oName = item.ownerName || 'Unassigned';
      const vName = (item.vesselName || 'UNKNOWN VESSEL').trim().toUpperCase();
      if (!itemsByOwnerVessel.has(oName)) itemsByOwnerVessel.set(oName, new Map());
      const vMap = itemsByOwnerVessel.get(oName)!;
      if (!vMap.has(vName)) vMap.set(vName, []);
      vMap.get(vName)!.push(item);
    }

    const groups = summaryGroups
      .map((g) => {
        const vMap = itemsByOwnerVessel.get(g.ownerName);
        const vesselEntries = g.vessels
          .map((sv) => {
            const vItems = vMap?.get(sv.vesselName) ?? [];
            if (vItems.length === 0) return null;
            const buckets = computeAgeingBuckets(vItems);
            return {
              summary: sv,
              items: vItems,
              buckets,
            };
          })
          .filter((entry): entry is NonNullable<typeof entry> => entry !== null);

        if (vesselEntries.length === 0) return null;

        const ownerItems = vesselEntries.flatMap((ve) => ve.items);
        const ownerBuckets = computeAgeingBuckets(ownerItems);

        return {
          summary: g,
          vessels: vesselEntries,
          buckets: ownerBuckets,
        };
      })
      .filter((entry): entry is NonNullable<typeof entry> => entry !== null);

    const allRoleItems = groups.flatMap((g) => g.vessels.flatMap((v) => v.items));
    const roleBuckets = computeAgeingBuckets(allRoleItems);

    return {
      groups,
      roleBuckets,
      assignedVesselsCount: groups.reduce((acc, g) => acc + g.vessels.length, 0),
    };
  }, [items, summaryGroups, role]);

  const prevAutoExpandRef = useRef(autoExpandMatches);
  const groupVesselSignature = useMemo(
    () =>
      groupedData.groups
        .map((g) => `${g.summary.ownerName}:${g.vessels.map((v) => v.summary.vesselName).join(',')}`)
        .join('|'),
    [groupedData.groups]
  );

  // Auto-open matching vessels when user comes via Dashboard drilldown or searches / selects a vessel.
  // Keyed on the owner/vessel signature rather than groupedData.groups's array identity so
  // background refetches don't collapse or reset drawers the user currently has open.
  useEffect(() => {
    if (autoExpandMatches && groupedData.groups.length > 0) {
      const next: Record<string, DrawerBracketFilter> = {};
      const defaultBracket: DrawerBracketFilter =
        selectedAgeingBracket === '90+ Days' ||
        selectedAgeingBracket === '30 to 90 Days' ||
        selectedAgeingBracket === 'Below 30 Days'
          ? selectedAgeingBracket
          : 'ALL';
      for (const g of groupedData.groups) {
        for (const v of g.vessels) {
          if (v.items.length > 0) {
            next[`${role}:${g.summary.ownerName}:${v.summary.vesselName}`] = defaultBracket;
          }
        }
      }
      setExpandedVessels(next);
    } else if (!autoExpandMatches && prevAutoExpandRef.current) {
      setExpandedVessels({});
    }
    prevAutoExpandRef.current = autoExpandMatches;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoExpandMatches, selectedAgeingBracket, groupVesselSignature, role]);

  const expandableKeys = useMemo(() => {
    const keys: string[] = [];
    for (const g of groupedData.groups) {
      for (const v of g.vessels) {
        if (v.items.length > 0) {
          keys.push(`${role}:${g.summary.ownerName}:${v.summary.vesselName}`);
        }
      }
    }
    return keys;
  }, [groupedData.groups, role]);

  const areAllExpanded =
    expandableKeys.length > 0 && expandableKeys.every((k) => Boolean(expandedVessels[k]));

  function toggleExpandAll() {
    if (areAllExpanded) {
      setExpandedVessels({});
    } else {
      const next: Record<string, DrawerBracketFilter> = {};
      for (const k of expandableKeys) {
        next[k] = 'ALL';
      }
      setExpandedVessels(next);
    }
  }

  function handleVesselToggle(ownerName: string, vesselName: string, itemCount: number, bracket?: DrawerBracketFilter) {
    if (itemCount === 0) return;
    const key = `${role}:${ownerName}:${vesselName}`;
    setExpandedVessels((prev) => {
      const current = prev[key];
      const nextBracket = bracket ?? 'ALL';
      if (current && (bracket === undefined || current === nextBracket)) {
        const copy = { ...prev };
        delete copy[key];
        return copy;
      }
      return { ...prev, [key]: nextBracket };
    });
  }

  function setVesselDrawerBracket(key: string, bracket: DrawerBracketFilter) {
    setExpandedVessels((prev) => ({ ...prev, [key]: bracket }));
  }

  function sortIndicator(column: GroupedSortColumn) {
    if (sortBy !== column) return null;
    return <span className="sort-indicator">{sortDir === 'asc' ? '▲' : '▼'}</span>;
  }

  function renderDrawerSubTable(vesselName: string, vesselItems: PendingItem[], vKey: string, activeBracket: DrawerBracketFilter, buckets: ReturnType<typeof computeAgeingBuckets>) {
    const visibleItems = filterItemsByBracket(vesselItems, activeBracket);

    return (
      <div className={`vessel-inline-drawer role-${role.toLowerCase()}`}>
        <div className="vessel-inline-drawer-bar">
          <div className="vessel-inline-drawer-left">
            <span className="vessel-inline-drawer-title">
              {vesselName} — {stage} Details
            </span>
            <span className="vessel-inline-drawer-count">
              Showing {visibleItems.length} of {vesselItems.length}
            </span>

            {!isAgeing90Mode && (
              <div className="vessel-inline-drawer-tabs">
                <button
                  type="button"
                  className={`drawer-filter-pill ${activeBracket === 'ALL' ? 'active' : ''}`}
                  onClick={() => setVesselDrawerBracket(vKey, 'ALL')}
                >
                  All ({buckets.total})
                </button>
                {buckets.above90 > 0 && (
                  <button
                    type="button"
                    className={`drawer-filter-pill pill-90 ${activeBracket === '90+ Days' ? 'active' : ''}`}
                    onClick={() => setVesselDrawerBracket(vKey, '90+ Days')}
                  >
                    90+d ({buckets.above90})
                  </button>
                )}
                {buckets.between3090 > 0 && (
                  <button
                    type="button"
                    className={`drawer-filter-pill pill-3090 ${activeBracket === '30 to 90 Days' ? 'active' : ''}`}
                    onClick={() => setVesselDrawerBracket(vKey, '30 to 90 Days')}
                  >
                    30–90d ({buckets.between3090})
                  </button>
                )}
                {buckets.below30 > 0 && (
                  <button
                    type="button"
                    className={`drawer-filter-pill pill-030 ${activeBracket === 'Below 30 Days' ? 'active' : ''}`}
                    onClick={() => setVesselDrawerBracket(vKey, 'Below 30 Days')}
                  >
                    &lt;30d ({buckets.below30})
                  </button>
                )}
              </div>
            )}
          </div>

          <div className="vessel-inline-drawer-right">
            {isAgeing90Mode && onVesselReviewEmail && (
              <button
                type="button"
                className="btn-vessel-review-mail grouped-inline-mail-btn"
                onClick={() => onVesselReviewEmail(vesselName)}
              >
                <MailIcon />
                <span>Send Review Email</span>
              </button>
            )}
            <button
              type="button"
              className="drawer-close-btn"
              onClick={() =>
                setExpandedVessels((prev) => {
                  const copy = { ...prev };
                  delete copy[vKey];
                  return copy;
                })
              }
              title={`Collapse ${vesselName} details`}
            >
              Close ×
            </button>
          </div>
        </div>

        <div className="vessel-inline-subtable-wrap">
          <table className="vessel-inline-items-table">
            <thead>
              {isAgeing90Mode ? (
                <tr>
                  <th style={{ width: '44px', textAlign: 'center' }}>#</th>
                  <th className="sortable" style={{ width: '165px' }} onClick={() => onSort('referenceNo')}>
                    PR Reference No. {sortIndicator('referenceNo')}
                  </th>
                  <th className="sortable" style={{ width: '110px' }} onClick={() => onSort('referenceDate')}>
                    Created {sortIndicator('referenceDate')}
                  </th>
                  <th style={{ width: '105px' }}>Department</th>
                  <th className="sortable" onClick={() => onSort('title')}>
                    Description / Equipment {sortIndicator('title')}
                  </th>
                  <th style={{ width: '95px', textAlign: 'center' }}>Priority</th>
                  <th className="sortable" style={{ width: '120px', textAlign: 'center' }} onClick={() => onSort('status')}>
                    Status {sortIndicator('status')}
                  </th>
                  <th className="sortable" style={{ width: '85px', textAlign: 'center' }} onClick={() => onSort('ageingDays')}>
                    Ageing {sortIndicator('ageingDays')}
                  </th>
                </tr>
              ) : stage === 'Requisition' ? (
                <tr>
                  <th style={{ width: '44px', textAlign: 'center' }}>#</th>
                  <th className="sortable" style={{ width: '185px' }} onClick={() => onSort('referenceNo')}>
                    PR Reference No. {sortIndicator('referenceNo')}
                  </th>
                  <th className="sortable" onClick={() => onSort('title')}>
                    Title / Description {sortIndicator('title')}
                  </th>
                  <th className="sortable" style={{ width: '140px' }} onClick={() => onSort('status')}>
                    Status {sortIndicator('status')}
                  </th>
                  <th className="sortable" style={{ width: '90px', textAlign: 'center' }} onClick={() => onSort('ageingDays')}>
                    Ageing {sortIndicator('ageingDays')}
                  </th>
                  <th className="sortable" style={{ width: '115px' }} onClick={() => onSort('referenceDate')}>
                    Date {sortIndicator('referenceDate')}
                  </th>
                </tr>
              ) : stage === 'Purchase Order' ? (
                <tr>
                  <th style={{ width: '44px', textAlign: 'center' }}>#</th>
                  <th className="sortable" style={{ width: '175px' }} onClick={() => onSort('referenceNo')}>
                    PO Number {sortIndicator('referenceNo')}
                  </th>
                  <th className="sortable" onClick={() => onSort('title')}>
                    Title / Description {sortIndicator('title')}
                  </th>
                  <th className="sortable" style={{ width: '220px' }} onClick={() => onSort('vendor')}>
                    Vendor {sortIndicator('vendor')}
                  </th>
                  <th className="sortable" style={{ width: '130px' }} onClick={() => onSort('status')}>
                    Status {sortIndicator('status')}
                  </th>
                  <th className="sortable" style={{ width: '85px', textAlign: 'center' }} onClick={() => onSort('ageingDays')}>
                    Ageing {sortIndicator('ageingDays')}
                  </th>
                  <th className="sortable" style={{ width: '110px' }} onClick={() => onSort('referenceDate')}>
                    Date {sortIndicator('referenceDate')}
                  </th>
                </tr>
              ) : (
                <tr>
                  <th style={{ width: '44px', textAlign: 'center' }}>#</th>
                  <th className="sortable" style={{ width: '195px' }} onClick={() => onSort('referenceNo')}>
                    Invoice No. {sortIndicator('referenceNo')}
                  </th>
                  <th className="sortable" onClick={() => onSort('vendor')}>
                    Vendor {sortIndicator('vendor')}
                  </th>
                  <th className="sortable" style={{ width: '145px' }} onClick={() => onSort('status')}>
                    Status {sortIndicator('status')}
                  </th>
                  <th className="sortable" style={{ width: '90px', textAlign: 'center' }} onClick={() => onSort('ageingDays')}>
                    Ageing {sortIndicator('ageingDays')}
                  </th>
                  <th className="sortable" style={{ width: '115px' }} onClick={() => onSort('referenceDate')}>
                    Date {sortIndicator('referenceDate')}
                  </th>
                </tr>
              )}
            </thead>
            <tbody>
              {visibleItems.length === 0 ? (
                <tr>
                  <td colSpan={isAgeing90Mode ? 8 : stage === 'Purchase Order' ? 7 : 6} className="drawer-empty-row">
                    No items in this ageing bracket.
                  </td>
                </tr>
              ) : (
                visibleItems.map((item, idx) => (
                  <tr key={`${item.referenceNo ?? 'row'}-${idx}`}>
                    <td style={{ textAlign: 'center', color: '#94a3b8', fontSize: '11.5px', fontWeight: 600 }}>
                      {idx + 1}
                    </td>
                    {isAgeing90Mode ? (
                      <>
                        <td className="pr-reference-no-cell">{item.referenceNo ?? '—'}</td>
                        <td className="date-cell">{formatDisplayDate(item.referenceDate)}</td>
                        <td className="vessel-table-dept">{item.department || item.reqCategory || 'Technical'}</td>
                        <td className="grouped-title-wrap-cell">{item.title ?? '—'}</td>
                        <td style={{ textAlign: 'center' }}>
                          {item.critical ? (
                            <span className="vessel-prio-badge badge-critical">CRITICAL</span>
                          ) : (
                            <span className="vessel-prio-badge badge-normal">{(item.priority || 'NORMAL').toUpperCase()}</span>
                          )}
                        </td>
                        <td style={{ textAlign: 'center' }}>
                          {renderStatusPill(stage, item.status, item.ownerRole, subFilter)}
                        </td>
                        <td style={{ textAlign: 'center' }}>
                          <span className={`ageing-chip ${getAgeingClass(item.ageingDays)}`}>
                            {item.ageingDays !== null ? `${item.ageingDays}d` : '—'}
                          </span>
                        </td>
                      </>
                    ) : stage === 'Requisition' ? (
                      <>
                        <td className="pr-reference-no-cell">{item.referenceNo ?? '—'}</td>
                        <td className="grouped-title-wrap-cell">{item.title ?? '—'}</td>
                        <td>{renderStatusPill(stage, item.status, item.ownerRole, subFilter)}</td>
                        <td style={{ textAlign: 'center' }}>
                          <span className={`ageing-chip ${getAgeingClass(item.ageingDays)}`}>
                            {item.ageingDays !== null ? `${item.ageingDays}d` : '—'}
                          </span>
                        </td>
                        <td className="date-cell">{formatDisplayDate(item.referenceDate)}</td>
                      </>
                    ) : stage === 'Purchase Order' ? (
                      <>
                        <td className="pr-reference-no-cell">{item.referenceNo ?? '—'}</td>
                        <td className="grouped-title-wrap-cell">{item.title ?? '—'}</td>
                        <td className="grouped-vendor-wrap-cell">{item.vendor ?? '—'}</td>
                        <td>{renderStatusPill(stage, item.status, item.ownerRole, subFilter)}</td>
                        <td style={{ textAlign: 'center' }}>
                          <span className={`ageing-chip ${getAgeingClass(item.ageingDays)}`}>
                            {item.ageingDays !== null ? `${item.ageingDays}d` : '—'}
                          </span>
                        </td>
                        <td className="date-cell">{formatDisplayDate(item.referenceDate)}</td>
                      </>
                    ) : (
                      <>
                        <td className="pr-reference-no-cell">{item.referenceNo ?? '—'}</td>
                        <td className="grouped-vendor-wrap-cell">{item.vendor ?? '—'}</td>
                        <td>{renderStatusPill(stage, item.status, item.ownerRole, subFilter)}</td>
                        <td style={{ textAlign: 'center' }}>
                          <span className={`ageing-chip ${getAgeingClass(item.ageingDays)}`}>
                            {item.ageingDays !== null ? `${item.ageingDays}d` : '—'}
                          </span>
                        </td>
                        <td className="date-cell">{formatDisplayDate(item.referenceDate)}</td>
                      </>
                    )}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  return (
    <div className={`pending-dashboard-card card-role-${role.toLowerCase()}`}>
      <div className="pending-dashboard-card-header">
        <div className="pending-dashboard-card-title-group">
          <div className={`pending-dashboard-role-badge ${roleColorClass}`}>
            {role === 'TSI' ? (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <circle cx="12" cy="12" r="10" />
                <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" />
              </svg>
            ) : (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
                <circle cx="9" cy="7" r="4" />
                <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
                <path d="M16 3.13a4 4 0 0 1 0 7.75" />
              </svg>
            )}
            <span>{roleLabel(role)}</span>
          </div>
          <h2 className="pending-dashboard-card-title">{title}</h2>
        </div>

        <div className="pending-dashboard-card-stats-pills">
          {expandableKeys.length > 0 && (
            <button
              type="button"
              className="grouped-collapse-all-btn"
              onClick={toggleExpandAll}
              title={areAllExpanded ? 'Close all expanded vessel details' : 'Open all vessels to show all items'}
            >
              <ChevronIcon open={areAllExpanded} />
              <span>{areAllExpanded ? 'Close All' : 'Expand All'}</span>
            </button>
          )}
          <span className="pending-stat-pill">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <circle cx="12" cy="5" r="3" />
              <line x1="12" y1="22" x2="12" y2="8" />
              <path d="M5 12H2a10 10 0 0 0 20 0h-3" />
            </svg>
            <span className="stat-pill-label">Vessels:</span>
            <span className="stat-pill-value">{groupedData.assignedVesselsCount}</span>
          </span>
          <span className="pending-stat-pill highlight">
            <span className="stat-pill-label">{hasActiveItemFilter ? 'Filtered Pending:' : 'Total Pending:'}</span>
            <span className="stat-pill-value">{groupedData.roleBuckets.total}</span>
          </span>
        </div>
      </div>

      <div className="pending-dashboard-table-scroll">
        <table className="data-table pending-dashboard-table pending-expandable-dashboard-table">
          <thead>
            <tr>
              <th style={{ width: '185px' }}>
                <div className="th-content-wrap">
                  <span className="th-dot dot-owner" />
                  <span>Owner ({roleLabel(role)})</span>
                </div>
              </th>
              <th style={{ width: '205px' }}>
                <div className="th-content-wrap">
                  <span className="th-dot dot-vessel" />
                  <span>Vessel</span>
                </div>
              </th>
              {isAgeing90Mode ? (
                <>
                  <th style={{ width: '112px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span className="th-dot dot-age-90" />
                      <span>Overdue (90+d)</span>
                    </div>
                  </th>
                  <th style={{ width: '94px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span className="th-dot dot-age-30-90" />
                      <span>Critical</span>
                    </div>
                  </th>
                  <th style={{ width: '90px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span className="th-dot dot-total" />
                      <span>Max Age</span>
                    </div>
                  </th>
                  <th style={{ width: '116px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span>Action</span>
                    </div>
                  </th>
                </>
              ) : (
                <>
                  <th style={{ width: '96px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span className="th-dot dot-age-90" />
                      <span>90+ Days</span>
                    </div>
                  </th>
                  <th style={{ width: '105px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span className="th-dot dot-age-30-90" />
                      <span>30–90 Days</span>
                    </div>
                  </th>
                  <th style={{ width: '96px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span className="th-dot dot-age-0-30" />
                      <span>&lt; 30 Days</span>
                    </div>
                  </th>
                  <th style={{ width: '84px', textAlign: 'center' }}>
                    <div className="th-content-wrap center">
                      <span className="th-dot dot-total" />
                      <span>Total</span>
                    </div>
                  </th>
                </>
              )}
              <th style={{ width: '255px', textAlign: 'center' }}>
                <div className="th-content-wrap center">
                  <span className="th-dot dot-trend" />
                  <span>5-Week Trend {weekLabels && weekLabels.length >= 5 ? `(${weekLabels[0]} → ${weekLabels[4]})` : ''}</span>
                </div>
              </th>
            </tr>
          </thead>

          <tbody>
            {groupedData.groups.length === 0 ? (
              <tr>
                <td colSpan={7} className="pending-items-empty">
                  No {roleLabel(role)} pending items match the current filters.
                </td>
              </tr>
            ) : (
              groupedData.groups.map((g) => {
                const ownerName = g.summary.ownerName;
                const ownerRowSpan = g.vessels.reduce((acc, v) => {
                  const key = `${role}:${ownerName}:${v.summary.vesselName}`;
                  return acc + (expandedVessels[key] ? 2 : 1);
                }, 0);
                const hasAnyExpanded = g.vessels.some(
                  (v) => Boolean(expandedVessels[`${role}:${ownerName}:${v.summary.vesselName}`])
                );

                return (
                  <React.Fragment key={ownerName}>
                    {g.vessels.map((v, vIdx) => {
                      const vName = v.summary.vesselName;
                      const vKey = `${role}:${ownerName}:${vName}`;
                      const openBracket = expandedVessels[vKey];
                      const isOpen = Boolean(openBracket);
                      const canOpen = v.items.length > 0;

                      return (
                        <React.Fragment key={`${ownerName}-${vName}`}>
                          <tr
                            className={`dashboard-vessel-row ${canOpen ? 'is-clickable-vessel-row' : ''} ${
                              isOpen ? 'is-expanded-row' : ''
                            }`}
                            onClick={() => handleVesselToggle(ownerName, vName, v.items.length)}
                            title={
                              canOpen
                                ? isOpen
                                  ? `Click to collapse ${vName} items`
                                  : `Click to view ${v.items.length} ${stage} item(s) for ${vName}`
                                : `${vName}: 0 pending items`
                            }
                          >
                            {vIdx === 0 && (
                              <td
                                rowSpan={ownerRowSpan}
                                className={`dashboard-owner-cell ${hasAnyExpanded ? 'has-expanded-child' : ''}`}
                                onClick={(e) => e.stopPropagation()}
                              >
                                <div className={hasAnyExpanded ? 'owner-sticky-content' : ''}>
                                  <div className="dashboard-owner-name-wrap">
                                    <div className={`dashboard-owner-avatar ${role === 'TSI' ? 'avatar-tsi' : 'avatar-ta'}`}>
                                      {getInitials(ownerName)}
                                    </div>
                                    <div className="dashboard-owner-text">
                                      <span className="dashboard-owner-name">{ownerName}</span>
                                      <span className="dashboard-owner-sub">
                                        {g.vessels.length} Pending {g.vessels.length === 1 ? 'Vessel' : 'Vessels'}
                                      </span>
                                    </div>
                                  </div>
                                </div>
                              </td>
                            )}

                            <td className="vessel-name-cell">
                              <div className="dashboard-vessel-name-wrap">
                                <span className={`vessel-expand-caret ${isOpen ? 'open' : ''} ${!canOpen ? 'disabled' : ''}`}>
                                  <ChevronIcon open={isOpen} />
                                </span>
                                <div className="vessel-icon-circle">
                                  <svg className="vessel-ship-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                                    <path d="M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1 .6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1" />
                                    <path d="M19.38 20A11.6 11.6 0 0 0 21 14l-9-4-9 4c0 2.9.94 5.34 2.81 7" />
                                    <path d="M10 4V1" />
                                    <path d="M14 4V1" />
                                    <path d="M12 1v9" />
                                  </svg>
                                </div>
                                <span className="vessel-text-bold">{vName}</span>
                              </div>
                            </td>

                            {isAgeing90Mode ? (
                              <>
                                <td style={{ textAlign: 'center' }} onClick={(e) => e.stopPropagation()}>
                                  {v.buckets.total > 0 ? (
                                    <button
                                      type="button"
                                      className={`dashboard-cell-badge badge-age90 ${isOpen ? 'is-active-badge' : ''}`}
                                      onClick={() => handleVesselToggle(ownerName, vName, v.items.length, 'ALL')}
                                      title={`View ${v.buckets.total} overdue PR(s) for ${vName}`}
                                    >
                                      {v.buckets.total}
                                    </button>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                                <td style={{ textAlign: 'center' }} onClick={(e) => e.stopPropagation()}>
                                  {v.buckets.criticalCount > 0 ? (
                                    <button
                                      type="button"
                                      className="dashboard-cell-badge badge-age3090"
                                      onClick={() => handleVesselToggle(ownerName, vName, v.items.length, 'ALL')}
                                      title={`${v.buckets.criticalCount} critical PR(s) in ${vName}`}
                                    >
                                      {v.buckets.criticalCount}
                                    </button>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                                <td style={{ textAlign: 'center' }}>
                                  {v.buckets.maxAge > 0 ? (
                                    <span className={`ageing-chip ${v.buckets.maxAge >= 120 ? 'ageing-red' : 'ageing-yellow'}`}>
                                      {v.buckets.maxAge}d
                                    </span>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                                <td style={{ textAlign: 'center' }} onClick={(e) => e.stopPropagation()}>
                                  {v.items.length > 0 && onVesselReviewEmail ? (
                                    <button
                                      type="button"
                                      className="btn-vessel-review-mail grouped-inline-mail-btn"
                                      onClick={() => onVesselReviewEmail(vName)}
                                      title={`Send technical review inquiry email for ${vName}`}
                                    >
                                      <MailIcon />
                                      <span>Review Email</span>
                                    </button>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                              </>
                            ) : (
                              <>
                                <td style={{ textAlign: 'center' }} onClick={(e) => e.stopPropagation()}>
                                  {v.buckets.above90 > 0 ? (
                                    <button
                                      type="button"
                                      className={`dashboard-cell-badge badge-age90 ${
                                        openBracket === '90+ Days' ? 'is-active-badge' : ''
                                      }`}
                                      onClick={() => handleVesselToggle(ownerName, vName, v.items.length, '90+ Days')}
                                      title={`Open ${v.buckets.above90} item(s) > 90 days for ${vName}`}
                                    >
                                      {v.buckets.above90}
                                    </button>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                                <td style={{ textAlign: 'center' }} onClick={(e) => e.stopPropagation()}>
                                  {v.buckets.between3090 > 0 ? (
                                    <button
                                      type="button"
                                      className={`dashboard-cell-badge badge-age3090 ${
                                        openBracket === '30 to 90 Days' ? 'is-active-badge' : ''
                                      }`}
                                      onClick={() => handleVesselToggle(ownerName, vName, v.items.length, '30 to 90 Days')}
                                      title={`Open ${v.buckets.between3090} item(s) 30–90 days for ${vName}`}
                                    >
                                      {v.buckets.between3090}
                                    </button>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                                <td style={{ textAlign: 'center' }} onClick={(e) => e.stopPropagation()}>
                                  {v.buckets.below30 > 0 ? (
                                    <button
                                      type="button"
                                      className={`dashboard-cell-badge badge-age030 ${
                                        openBracket === 'Below 30 Days' ? 'is-active-badge' : ''
                                      }`}
                                      onClick={() => handleVesselToggle(ownerName, vName, v.items.length, 'Below 30 Days')}
                                      title={`Open ${v.buckets.below30} item(s) < 30 days for ${vName}`}
                                    >
                                      {v.buckets.below30}
                                    </button>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                                <td style={{ textAlign: 'center' }} onClick={(e) => e.stopPropagation()}>
                                  {v.buckets.total > 0 ? (
                                    <button
                                      type="button"
                                      className={`dashboard-cell-badge badge-total ${
                                        openBracket === 'ALL' ? 'is-active-badge' : ''
                                      }`}
                                      onClick={() => handleVesselToggle(ownerName, vName, v.items.length, 'ALL')}
                                      title={`Open all ${v.buckets.total} item(s) for ${vName}`}
                                    >
                                      {v.buckets.total}
                                    </button>
                                  ) : (
                                    <span className="dashboard-zero-cell">—</span>
                                  )}
                                </td>
                              </>
                            )}

                            <td style={{ textAlign: 'center', minWidth: '240px' }}>
                              <TrendTimeline
                                trend={v.summary.weeklyTrend}
                                statuses={v.summary.weeklyTrendStatuses}
                                diff={v.summary.trendDiff}
                                status={v.summary.trendStatus}
                                weekLabels={weekLabels}
                              />
                            </td>
                          </tr>

                          {/* Expanded Inline Vessel Items Drawer */}
                          {isOpen && openBracket && (
                            <tr className="vessel-inline-drawer-row">
                              <td colSpan={6} className="vessel-inline-drawer-cell">
                                {renderDrawerSubTable(vName, v.items, vKey, openBracket, v.buckets)}
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}

                    {/* Owner Subtotal Row */}
                    <tr className="dashboard-subtotal-row">
                      <td colSpan={2} className="dashboard-subtotal-label">
                        <div className="subtotal-chip-container">
                          <div className="subtotal-chip-badge">
                            <span className="subtotal-sigma-symbol">∑</span>
                            <span className="subtotal-chip-tag">SUBTOTAL</span>
                          </div>
                          <span className="subtotal-owner-chip-name">{ownerName}</span>
                          <span className="subtotal-vessel-count-chip">
                            {g.vessels.length} {g.vessels.length === 1 ? 'Vessel' : 'Vessels'}
                          </span>
                        </div>
                      </td>

                      {isAgeing90Mode ? (
                        <>
                          <td style={{ textAlign: 'center' }}>
                            <span className="dashboard-subtotal-badge badge-age90-sub">{g.buckets.total}</span>
                          </td>
                          <td style={{ textAlign: 'center' }}>
                            {g.buckets.criticalCount > 0 ? (
                              <span className="dashboard-subtotal-badge badge-age3090-sub">{g.buckets.criticalCount}</span>
                            ) : (
                              <span className="dashboard-zero-cell">—</span>
                            )}
                          </td>
                          <td style={{ textAlign: 'center' }}>
                            <span className="dashboard-subtotal-badge badge-total">{g.buckets.maxAge}d</span>
                          </td>
                          <td style={{ textAlign: 'center' }}>
                            <span className="dashboard-zero-cell">—</span>
                          </td>
                        </>
                      ) : (
                        <>
                          <td style={{ textAlign: 'center' }}>
                            {g.buckets.above90 > 0 ? (
                              <span className="dashboard-subtotal-badge badge-age90-sub">{g.buckets.above90}</span>
                            ) : (
                              <span className="dashboard-zero-cell">—</span>
                            )}
                          </td>
                          <td style={{ textAlign: 'center' }}>
                            {g.buckets.between3090 > 0 ? (
                              <span className="dashboard-subtotal-badge badge-age3090-sub">{g.buckets.between3090}</span>
                            ) : (
                              <span className="dashboard-zero-cell">—</span>
                            )}
                          </td>
                          <td style={{ textAlign: 'center' }}>
                            {g.buckets.below30 > 0 ? (
                              <span className="dashboard-subtotal-badge badge-age030-sub">{g.buckets.below30}</span>
                            ) : (
                              <span className="dashboard-zero-cell">—</span>
                            )}
                          </td>
                          <td style={{ textAlign: 'center' }}>
                            {g.buckets.total > 0 ? (
                              <span className="dashboard-subtotal-badge badge-total">{g.buckets.total}</span>
                            ) : (
                              <span className="dashboard-zero-cell">—</span>
                            )}
                          </td>
                        </>
                      )}

                      <td style={{ textAlign: 'center', minWidth: '240px' }}>
                        <TrendTimeline
                          trend={g.summary.weeklyTrend}
                          statuses={g.summary.weeklyTrendStatuses}
                          diff={g.summary.trendDiff}
                          status={g.summary.trendStatus}
                          weekLabels={weekLabels}
                        />
                      </td>
                    </tr>
                  </React.Fragment>
                );
              })
            )}
          </tbody>

          {groupedData.groups.length > 0 && (
            <tfoot>
              <tr className="dashboard-grand-total-row">
                <td colSpan={2} className="dashboard-grand-total-label">
                  <div className="grand-total-wrap">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5" />
                    </svg>
                    <span className="grand-total-title">
                      {roleLabel(role)} {hasActiveItemFilter ? 'Filtered' : 'Total'} Pending
                    </span>
                  </div>
                </td>

                {isAgeing90Mode ? (
                  <>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-grand-badge badge-age90-grand">{groupedData.roleBuckets.total}</span>
                    </td>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-grand-badge badge-age3090-grand">{groupedData.roleBuckets.criticalCount}</span>
                    </td>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-grand-badge badge-total">{groupedData.roleBuckets.maxAge}d</span>
                    </td>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-zero-cell">—</span>
                    </td>
                  </>
                ) : (
                  <>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-grand-badge badge-age90-grand">{groupedData.roleBuckets.above90}</span>
                    </td>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-grand-badge badge-age3090-grand">{groupedData.roleBuckets.between3090}</span>
                    </td>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-grand-badge badge-age030-grand">{groupedData.roleBuckets.below30}</span>
                    </td>
                    <td style={{ textAlign: 'center' }}>
                      <span className="dashboard-grand-badge badge-total">{groupedData.roleBuckets.total}</span>
                    </td>
                  </>
                )}

                <td style={{ textAlign: 'center', minWidth: '240px' }}>
                  <TrendTimeline
                    trend={summaryTotals.weeklyTrend}
                    statuses={summaryTotals.weeklyTrendStatuses}
                    diff={summaryTotals.trendDiff}
                    status={summaryTotals.trendStatus}
                    weekLabels={weekLabels}
                  />
                </td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </div>
  );
}
