import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import './PaginationBar.css';

const DEFAULT_PAGE_SIZE_OPTIONS = [25, 50, 75, 100, 150, 200];

export interface PaginationBarProps {
  page: number;
  totalPages: number;
  pageSize: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (size: number) => void;
  totalCount?: number;
  totalLabel?: string;
  pageSizeOptions?: number[];
  minPageSize?: number;
  maxPageSize?: number;
}

/**
 * Builds the page number sequence around `currentPage` with `siblingCount`
 * pages before and after the active page (default 6 -> more than 5 on each side).
 */
export function getPaginationItems(
  currentPage: number,
  totalPages: number,
  siblingCount = 6,
): Array<number | 'ellipsis'> {
  const safeTotal = Math.max(1, totalPages);
  const current = Math.min(Math.max(1, currentPage), safeTotal);
  const leftSibling = Math.max(current - siblingCount, 1);
  const rightSibling = Math.min(current + siblingCount, safeTotal);

  const items: Array<number | 'ellipsis'> = [];

  if (leftSibling > 1) {
    items.push(1);
    if (leftSibling === 3) {
      items.push(2);
    } else if (leftSibling > 3) {
      items.push('ellipsis');
    }
  }

  for (let p = leftSibling; p <= rightSibling; p++) {
    items.push(p);
  }

  if (rightSibling < safeTotal) {
    if (rightSibling === safeTotal - 2) {
      items.push(safeTotal - 1);
    } else if (rightSibling < safeTotal - 2) {
      items.push('ellipsis');
    }
    items.push(safeTotal);
  }

  return items;
}

interface PageSizeDropdownProps {
  value: number;
  options: number[];
  minPageSize: number;
  maxPageSize: number;
  onChange: (size: number) => void;
}

function PageSizeDropdown({
  value,
  options,
  minPageSize,
  maxPageSize,
  onChange,
}: PageSizeDropdownProps) {
  const [open, setOpen] = useState(false);
  const [customInput, setCustomInput] = useState('');
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [pos, setPos] = useState<{ left: number; top?: number; bottom?: number } | null>(null);

  const isCustomValue = !options.includes(value);

  function updatePosition() {
    const el = triggerRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const panelWidth = 196;
    const estimatedHeight = 320;
    const spaceAbove = r.top - 8;
    const spaceBelow = window.innerHeight - r.bottom - 8;
    const openUp = spaceBelow < estimatedHeight && spaceAbove > spaceBelow;
    const left = Math.min(Math.max(8, r.left), window.innerWidth - panelWidth - 8);

    setPos({
      left,
      ...(openUp ? { bottom: window.innerHeight - r.top + 6 } : { top: r.bottom + 6 }),
    });
  }

  useLayoutEffect(() => {
    if (open) {
      updatePosition();
    } else {
      setPos(null);
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;

    function handleMouseDown(e: MouseEvent) {
      const target = e.target as Node;
      if (!triggerRef.current?.contains(target) && !panelRef.current?.contains(target)) {
        setOpen(false);
      }
    }

    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }

    document.addEventListener('mousedown', handleMouseDown);
    document.addEventListener('keydown', handleKeyDown);
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    return () => {
      document.removeEventListener('mousedown', handleMouseDown);
      document.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
    };
  }, [open]);

  function applySize(raw: number) {
    if (!Number.isFinite(raw)) return;
    const clamped = Math.max(minPageSize, Math.min(maxPageSize, Math.round(raw)));
    onChange(clamped);
    setCustomInput('');
    setOpen(false);
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={`pagination-dropdown-trigger${open ? ' open' : ''}`}
        onClick={() => {
          setCustomInput(isCustomValue ? String(value) : '');
          setOpen((prev) => !prev);
        }}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label="Rows per page"
      >
        <span className="pagination-dropdown-trigger-label">
          <span>{value}</span>
          {isCustomValue && <span className="pagination-custom-tag">Custom</span>}
        </span>
        <svg
          className={`pagination-dropdown-chevron${open ? ' open' : ''}`}
          width="12"
          height="12"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={panelRef}
            className="pagination-dropdown-panel"
            style={{ left: pos.left, top: pos.top, bottom: pos.bottom }}
            role="listbox"
            aria-label="Rows per page options"
          >
            <div className="pagination-dropdown-list">
              {options.map((n) => {
                const selected = n === value;
                return (
                  <button
                    key={n}
                    type="button"
                    role="option"
                    aria-selected={selected}
                    className={`pagination-dropdown-option${selected ? ' selected' : ''}`}
                    onClick={() => applySize(n)}
                  >
                    <span>{n} rows</span>
                    {selected && (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    )}
                  </button>
                );
              })}
            </div>

            <div className="pagination-dropdown-divider" />

            <div className="pagination-dropdown-custom-box">
              <div className="pagination-dropdown-custom-title">
                Custom ({minPageSize}–{maxPageSize})
              </div>
              <div className="pagination-dropdown-custom-row">
                <input
                  ref={inputRef}
                  type="number"
                  className="pagination-dropdown-custom-input"
                  placeholder="Enter…"
                  min={minPageSize}
                  max={maxPageSize}
                  value={customInput}
                  onChange={(e) => setCustomInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && customInput.trim()) {
                      e.preventDefault();
                      applySize(Number(customInput));
                    }
                  }}
                />
                <button
                  type="button"
                  className="pagination-dropdown-custom-apply"
                  disabled={!customInput.trim()}
                  onClick={() => customInput.trim() && applySize(Number(customInput))}
                >
                  Apply
                </button>
              </div>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}

export function PaginationBar({
  page,
  totalPages,
  pageSize,
  onPageChange,
  onPageSizeChange,
  totalCount,
  totalLabel = 'items found',
  pageSizeOptions = DEFAULT_PAGE_SIZE_OPTIONS,
  minPageSize = 5,
  maxPageSize = 1000,
}: PaginationBarProps) {
  const [isCompact, setIsCompact] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth < 768 : false,
  );

  useEffect(() => {
    function onResize() {
      setIsCompact(window.innerWidth < 768);
    }
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const safeTotalPages = Math.max(1, totalPages);
  const safePage = Math.min(Math.max(1, page), safeTotalPages);
  const siblingCount = isCompact ? 2 : 6;

  const pageItems = useMemo(
    () => getPaginationItems(safePage, safeTotalPages, siblingCount),
    [safePage, safeTotalPages, siblingCount],
  );

  return (
    <div className="tracker-pagination">
      <div className="pagination-left">
        <span className="pagination-label">Rows per page:</span>
        <PageSizeDropdown
          value={pageSize}
          options={pageSizeOptions}
          minPageSize={minPageSize}
          maxPageSize={maxPageSize}
          onChange={onPageSizeChange}
        />
      </div>

      <nav className="pagination-center-pages" aria-label="Pagination">
        <button
          type="button"
          className="pagination-arrow-btn"
          disabled={safePage <= 1}
          onClick={() => onPageChange(1)}
          title="First page"
          aria-label="First page"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="11 17 6 12 11 7" />
            <polyline points="18 17 13 12 18 7" />
          </svg>
        </button>
        <button
          type="button"
          className="pagination-arrow-btn"
          disabled={safePage <= 1}
          onClick={() => onPageChange(safePage - 1)}
          title="Previous page"
          aria-label="Previous page"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="15 18 9 12 15 6" />
          </svg>
        </button>

        {pageItems.map((item, idx) =>
          item === 'ellipsis' ? (
            <span key={`ellipsis-${idx}`} className="pagination-ellipsis" aria-hidden="true">
              …
            </span>
          ) : (
            <button
              key={item}
              type="button"
              className={`pagination-page-btn${item === safePage ? ' active' : ''}`}
              aria-current={item === safePage ? 'page' : undefined}
              onClick={() => item !== safePage && onPageChange(item)}
            >
              {item}
            </button>
          ),
        )}

        <button
          type="button"
          className="pagination-arrow-btn"
          disabled={safePage >= safeTotalPages}
          onClick={() => onPageChange(safePage + 1)}
          title="Next page"
          aria-label="Next page"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="9 18 15 12 9 6" />
          </svg>
        </button>
        <button
          type="button"
          className="pagination-arrow-btn"
          disabled={safePage >= safeTotalPages}
          onClick={() => onPageChange(safeTotalPages)}
          title="Last page"
          aria-label="Last page"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="13 17 18 12 13 7" />
            <polyline points="6 17 11 12 6 7" />
          </svg>
        </button>
      </nav>

      <div className="pagination-right">
        <span className="pagination-total">
          {totalCount !== undefined ? (
            <>
              <strong>{totalCount.toLocaleString()}</strong> {totalLabel}
            </>
          ) : (
            '...'
          )}
        </span>
      </div>
    </div>
  );
}
