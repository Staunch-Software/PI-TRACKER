import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { api, ApiError } from '../../lib/api';
import type { OwnerRecipient } from '../../shared';
import { ConfirmDialog } from '../../components/modals/ConfirmDialog';
import { OwnerRecipientModal } from '../../components/modals/OwnerRecipientModal';
import { EditIcon } from '../../components/common/EditIcon';
import { TrashIcon } from '../../components/common/TrashIcon';
import { Toast } from '../../components/common/Toast';

export function AdminOwnerRecipientsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [modalRecipient, setModalRecipient] = useState<OwnerRecipient | null>(null);
  const [isAdding, setIsAdding] = useState(false);
  const [confirmRecipient, setConfirmRecipient] = useState<OwnerRecipient | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const recipientsQuery = useQuery({
    queryKey: ['admin-owner-recipients'],
    queryFn: () => api.get<OwnerRecipient[]>('/owner-recipients?include_inactive=true'),
  });

  const deactivateMutation = useMutation({
    mutationFn: (recipient: OwnerRecipient) =>
      api.patch<OwnerRecipient>(`/owner-recipients/${recipient.id}`, { isActive: !recipient.isActive }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-owner-recipients'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
    },
    onError: (err) => setActionError(err instanceof ApiError ? err.message : 'Failed to update recipient.'),
    onSettled: () => setConfirmRecipient(null),
  });

  function handleToggleActive(recipient: OwnerRecipient) {
    setActionError(null);
    setConfirmRecipient(recipient);
  }

  return (
    <>
      <div className="admin-page-header">
        <div>
          <div className="admin-title-row">
            <h1 className="admin-page-title">Owner Recipients</h1>
            <div className="admin-page-count">
              <span className="count-number">{recipientsQuery.data ? recipientsQuery.data.length : 0}</span>
              <span className="count-label">Recipients</span>
            </div>
          </div>
          <p className="admin-page-subtitle">
            (Receive the "send owner reminder" email from Tracker)
          </p>
        </div>
        <button className="admin-btn-primary" onClick={() => setIsAdding(true)}>
          + Add Recipient
        </button>
      </div>

      <div className="admin-page-body">

      <div className="admin-card admin-table-wrapper">
        <table className="admin-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Email</th>
              <th style={{ textAlign: 'center' }}>Active</th>
              <th style={{ textAlign: 'center' }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {(recipientsQuery.data ?? []).map((r) => (
              <tr key={r.id}>
                <td>{r.name ?? '—'}</td>
                <td>{r.email}</td>
                <td style={{ textAlign: 'center' }}>
                  <span className={`admin-badge ${r.isActive ? 'active' : 'inactive'}`}>
                    {r.isActive ? '● Active' : '○ Inactive'}
                  </span>
                </td>
                <td style={{ textAlign: 'center' }}>
                  <div className="admin-row-actions">
                    <button className="admin-action-btn" title="Edit" onClick={() => setModalRecipient(r)}>
                      <EditIcon />
                    </button>
                    <button
                      className={`admin-action-btn${r.isActive ? ' danger' : ''}`}
                      title={r.isActive ? 'Deactivate' : 'Reactivate'}
                      onClick={() => handleToggleActive(r)}
                      disabled={deactivateMutation.isPending}
                    >
                      {r.isActive ? <TrashIcon /> : '↺'}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      </div>

      {(isAdding || modalRecipient) && (
        <OwnerRecipientModal
          recipient={modalRecipient}
          onClose={() => {
            setIsAdding(false);
            setModalRecipient(null);
          }}
        />
      )}

      {confirmRecipient && (
        <ConfirmDialog
          title={confirmRecipient.isActive ? 'Deactivate Owner Recipient' : 'Reactivate Owner Recipient'}
          message={
            confirmRecipient.isActive
              ? `Deactivate ${confirmRecipient.name ?? confirmRecipient.email}? They will stop receiving owner reminder emails.`
              : `Reactivate ${confirmRecipient.name ?? confirmRecipient.email}? They will start receiving owner reminder emails again.`
          }
          confirmLabel={confirmRecipient.isActive ? 'Deactivate' : 'Reactivate'}
          confirmingLabel={confirmRecipient.isActive ? 'Deactivating…' : 'Reactivating…'}
          variant={confirmRecipient.isActive ? 'danger' : 'primary'}
          isConfirming={deactivateMutation.isPending}
          onConfirm={() => deactivateMutation.mutate(confirmRecipient)}
          onCancel={() => setConfirmRecipient(null)}
        />
      )}

      {actionError && <Toast type="error" message={actionError} onClose={() => setActionError(null)} duration={5000} />}
    </>
  );
}
