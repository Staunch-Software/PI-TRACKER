import { useMemo, useRef, useState, type DragEvent, type FormEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import type { SoaLineItem } from '../../shared';

const NEW_VENDOR_VALUE = '__new__';

interface VendorOption {
  canonicalDomain: string;
  vendorLabel: string;
}

interface Props {
  items: SoaLineItem[];
  onClose: () => void;
}

interface UploadResult {
  soaDocumentId: string;
  lineItemCount: number;
  unparsed: boolean;
}

function dedupeVendors(items: SoaLineItem[]): VendorOption[] {
  const map = new Map<string, string>();
  for (const item of items) {
    if (!map.has(item.canonicalDomain)) {
      map.set(item.canonicalDomain, item.vendorNameRaw ?? item.canonicalDomain);
    }
  }
  return Array.from(map.entries())
    .map(([canonicalDomain, vendorLabel]) => ({ canonicalDomain, vendorLabel }))
    .sort((a, b) => a.vendorLabel.localeCompare(b.vendorLabel));
}

// yyyy-MM-ddThh:mm in the browser's local time, for the <input type="datetime-local"> default.
function nowLocalInputValue(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
}

export function SoaManualUploadModal({ items, onClose }: Props) {
  const vendorOptions = useMemo(() => dedupeVendors(items), [items]);
  const [selectedVendor, setSelectedVendor] = useState(vendorOptions[0]?.canonicalDomain ?? NEW_VENDOR_VALUE);
  const [newVendorName, setNewVendorName] = useState('');
  const [newVendorKey, setNewVendorKey] = useState('');
  const [receivedAt, setReceivedAt] = useState(nowLocalInputValue());
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<UploadResult | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const queryClient = useQueryClient();

  const ACCEPTED_EXTENSIONS = ['.pdf', '.xlsx', '.xlsm', '.eml'];

  function acceptFile(candidate: File | undefined | null) {
    if (!candidate) return;
    const name = candidate.name.toLowerCase();
    if (!ACCEPTED_EXTENSIONS.some((ext) => name.endsWith(ext))) {
      setError('Please choose a PDF, Excel (.xlsx/.xlsm), or .eml file');
      return;
    }
    setError(null);
    setFile(candidate);
  }

  function handleDragOver(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setIsDragOver(true);
  }

  function handleDragLeave(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setIsDragOver(false);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setIsDragOver(false);
    acceptFile(e.dataTransfer.files?.[0]);
  }

  const isNewVendor = selectedVendor === NEW_VENDOR_VALUE;

  const uploadMutation = useMutation({
    mutationFn: () => {
      if (!file) throw new ApiError(400, 'Please choose a file to upload');
      const vendorName = isNewVendor
        ? newVendorName.trim()
        : vendorOptions.find((v) => v.canonicalDomain === selectedVendor)?.vendorLabel ?? selectedVendor;
      const canonicalDomain = isNewVendor ? newVendorKey.trim().toLowerCase() : selectedVendor;
      if (!vendorName) throw new ApiError(400, 'Please enter the vendor name');
      if (!canonicalDomain) throw new ApiError(400, 'Please enter a short vendor key (e.g. acme-marine)');

      const formData = new FormData();
      formData.append('file', file);
      formData.append('vendor_name', vendorName);
      formData.append('canonical_domain', canonicalDomain);
      formData.append('received_at', new Date(receivedAt).toISOString());
      return api.postForm<UploadResult>('/soa-entries/manual-upload', formData);
    },
    onSuccess: (data) => {
      setResult(data);
      setError(null);
      queryClient.invalidateQueries({ queryKey: ['soa-entries'] });
      queryClient.invalidateQueries({ queryKey: ['soa-kpis'] });
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to upload SOA document.'),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    uploadMutation.mutate();
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-panel user-modal soa-upload-modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h2>Upload SOA Manually</h2>
          <button className="modal-close" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        {result ? (
          <>
            <div className="modal-body">
              {result.unparsed ? (
                <p>
                  The file was read but no recognizable invoice table was found. It's been added to the{' '}
                  <strong>Needs Triage</strong> tab so you can check it manually.
                </p>
              ) : (
                <p>
                  Uploaded successfully — <strong>{result.lineItemCount}</strong> line item
                  {result.lineItemCount === 1 ? '' : 's'} extracted and matched.
                </p>
              )}
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-primary" onClick={onClose}>
                Done
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={handleSubmit}>
            <div className="modal-body">
              <div className="field">
                <label>Vendor</label>
                <select value={selectedVendor} onChange={(e) => setSelectedVendor(e.target.value)}>
                  {vendorOptions.map((v) => (
                    <option key={v.canonicalDomain} value={v.canonicalDomain}>
                      {v.vendorLabel}
                    </option>
                  ))}
                  <option value={NEW_VENDOR_VALUE}>— Add new vendor —</option>
                </select>
                <p style={{ margin: '4px 0 0', fontSize: 12, color: 'var(--color-text-muted)' }}>
                  Picking an existing vendor replaces its current SOA, same as a new email would.
                </p>
              </div>

              {isNewVendor && (
                <>
                  <div className="field" style={{ marginTop: 14 }}>
                    <label>Vendor Name</label>
                    <input value={newVendorName} onChange={(e) => setNewVendorName(e.target.value)} placeholder="e.g. Acme Marine Supplies" required />
                  </div>
                  <div className="field" style={{ marginTop: 14 }}>
                    <label>Vendor Key</label>
                    <input value={newVendorKey} onChange={(e) => setNewVendorKey(e.target.value)} placeholder="e.g. acme-marine" required />
                    <p style={{ margin: '4px 0 0', fontSize: 12, color: 'var(--color-text-muted)' }}>
                      A short unique identifier — used to recognize this vendor on future uploads.
                    </p>
                  </div>
                </>
              )}

              <div className="field" style={{ marginTop: 14 }}>
                <label>SOA Received Date</label>
                <input type="datetime-local" value={receivedAt} onChange={(e) => setReceivedAt(e.target.value)} required />
              </div>

              <div className="field" style={{ marginTop: 14 }}>
                <label>SOA File (PDF, Excel, or .eml)</label>
                <div
                  className={`soa-upload-dropzone${isDragOver ? ' drag-over' : ''}`}
                  onDragOver={handleDragOver}
                  onDragLeave={handleDragLeave}
                  onDrop={handleDrop}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".pdf,.xlsx,.xlsm,.eml,application/pdf,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,message/rfc822"
                    onChange={(e) => acceptFile(e.target.files?.[0])}
                    style={{ display: 'none' }}
                  />
                  {file ? (
                    <p className="soa-upload-dropzone-filename">{file.name}</p>
                  ) : (
                    <>
                      <p>Drag & drop a file here, or click to browse</p>
                      <p style={{ margin: '4px 0 0', fontSize: 12, color: 'var(--color-text-muted)' }}>
                        A vendor's own SOA email saved as .eml works too — most SOAs live in the
                        email body, not an attachment.
                      </p>
                    </>
                  )}
                </div>
              </div>

              {error && <p className="form-error" style={{ marginTop: 14 }}>{error}</p>}
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={onClose}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={uploadMutation.isPending}>
                {uploadMutation.isPending ? 'Uploading…' : 'Upload & Extract'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
