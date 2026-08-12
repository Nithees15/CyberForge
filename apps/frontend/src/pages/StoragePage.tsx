// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useRef, useState } from 'react';
import { Download, HardDrive, Link2, Trash2, Upload } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Modal,
  Meter,
  Skeleton,
  Stat,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { usePresignObject, useStorageStatus } from '@/hooks/use-control';
import { useDeleteStorageObject, useStorageUsage, useUploadFile } from '@/hooks/use-platform';
import { useStorageObjects } from '@/hooks/use-control';
import { api } from '@/lib/api-client';
import { formatBytes, formatRelativeTime, humanize } from '@/lib/utils';

export default function StoragePage() {
  const { can } = usePermission();
  const fileInput = useRef<HTMLInputElement>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [kindFilter, setKindFilter] = useState<string>('');
  const [presigned, setPresigned] = useState<{ url: string; expiresAt: string } | null>(null);

  const { data: backend } = useStorageStatus();
  const presign = usePresignObject();

  const { data: usage, isLoading: usageLoading } = useStorageUsage();
  const {
    data: objects,
    isLoading,
    isError,
    refetch,
  } = useStorageObjects({ page_size: 50, ...(kindFilter ? { kind: kindFilter } : {}) });

  const upload = useUploadFile();
  const remove = useDeleteStorageObject();

  const capacityKnown = usage?.capacity_bytes != null && usage.free_bytes != null;
  const usedPercent =
    capacityKnown && usage.capacity_bytes
      ? ((usage.capacity_bytes - (usage.free_bytes ?? 0)) / usage.capacity_bytes) * 100
      : 0;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Storage"
        description="Snapshots, exports, reports, backups and uploads."
        actions={
          can('storage:write') && (
            <>
              <input
                ref={fileInput}
                type="file"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) upload.mutate({ file });
                  event.target.value = '';
                }}
              />
              <Button
                variant="primary"
                size="sm"
                leftIcon={<Upload className="h-4 w-4" />}
                loading={upload.isPending}
                onClick={() => fileInput.current?.click()}
              >
                Upload
              </Button>
            </>
          )
        }
      />

      {usageLoading ? (
        <Skeleton className="h-24" />
      ) : usage ? (
        <>
          {backend && !backend.available && (
        <div
          role="alert"
          className="rounded-xl border border-warning/40 bg-warning-soft px-4 py-3 text-sm text-warning"
        >
          <p className="font-medium">Object storage is degraded</p>
          <p className="mt-1 text-xs">
            Backend <strong>{backend.backend}</strong>
            {backend.detail ? `: ${backend.detail}` : '.'} Uploads fall back to the local
            filesystem, so artefacts stay on this host rather than in the bucket.
          </p>
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label="Total stored" value={usage.total_bytes_human} icon={<HardDrive className="h-4 w-4" />} />
            <Stat label="Objects" value={usage.total_objects} />
            <Stat
              label="Backend"
              value={<span className="text-base">{usage.backend}</span>}
              tone={usage.backend_available ? 'success' : 'danger'}
              hint={
                usage.backend === 'filesystem'
                  ? 'Local filesystem — MinIO was unreachable or is disabled'
                  : 'MinIO / S3-compatible object storage'
              }
            />
            <Stat
              label="Free space"
              value={capacityKnown ? formatBytes(usage.free_bytes) : 'n/a'}
              hint={capacityKnown ? undefined : 'Not reported by this backend'}
            />
          </div>

          {capacityKnown && (
            <Card>
              <CardBody>
                <div className="mb-2 flex items-center justify-between text-xs">
                  <span className="text-muted">Volume capacity</span>
                  <span className="tabular-nums">
                    {formatBytes((usage.capacity_bytes ?? 0) - (usage.free_bytes ?? 0))} /{' '}
                    {formatBytes(usage.capacity_bytes)}
                  </span>
                </div>
                <Meter value={usedPercent} label="Storage volume usage" />
              </CardBody>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle>By classification</CardTitle>
            </CardHeader>
            <CardBody>
              <div className="flex flex-wrap gap-2">
                <button type="button" onClick={() => setKindFilter('')}>
                  <Badge tone={kindFilter === '' ? 'accent' : 'neutral'}>All</Badge>
                </button>
                {usage.by_kind
                  .filter((entry) => entry.count > 0)
                  .map((entry) => (
                    <button key={entry.kind} type="button" onClick={() => setKindFilter(entry.kind)}>
                      <Badge tone={kindFilter === entry.kind ? 'accent' : 'neutral'}>
                        {humanize(entry.kind)} · {entry.count} · {entry.bytes_human}
                      </Badge>
                    </button>
                  ))}
              </div>
            </CardBody>
          </Card>
        </>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Objects</CardTitle>
        </CardHeader>
        <CardBody className="p-0">
          {isLoading ? (
            <div className="p-5">
              <Skeleton className="h-32" />
            </div>
          ) : isError ? (
            <ErrorState title="Could not load storage objects" onRetry={() => void refetch()} />
          ) : !objects?.items.length ? (
            <EmptyState
              icon={<HardDrive className="h-6 w-6" />}
              title="No objects stored"
              description="Snapshots, reports and exports appear here automatically as you create them."
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-subtle text-[0.625rem] uppercase tracking-wide text-faint">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">Filename</th>
                    <th className="px-4 py-2.5 font-medium">Kind</th>
                    <th className="px-4 py-2.5 font-medium">Size</th>
                    <th className="px-4 py-2.5 font-medium">Created</th>
                    <th className="px-4 py-2.5" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border-subtle)]">
                  {objects.items.map((object) => (
                    <tr key={object.id} className="transition-colors hover:bg-surface-hover">
                      <td className="max-w-64 truncate px-4 py-2.5 font-medium">{object.filename}</td>
                      <td className="px-4 py-2.5">
                        <Badge tone="neutral">{humanize(object.kind)}</Badge>
                      </td>
                      <td className="px-4 py-2.5 tabular-nums text-muted">{object.size_human}</td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-faint">
                        {formatRelativeTime(object.created_at)}
                      </td>
                      <td className="px-4 py-2.5">
                        <div className="flex justify-end gap-1">
                          <Button
                            size="icon-sm"
                            variant="ghost"
                            aria-label={`Download ${object.filename}`}
                            onClick={() =>
                              void api.download(`/storage/${object.id}/download`, object.filename)
                            }
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden />
                          </Button>
                          <Button
                            size="icon-sm"
                            variant="ghost"
                            aria-label={`Share link for ${object.filename}`}
                            loading={presign.isPending && presign.variables?.objectId === object.id}
                            onClick={() =>
                              presign.mutate(
                                { objectId: object.id, expiresIn: 3600 },
                                {
                                  onSuccess: (result) =>
                                    setPresigned({
                                      url: result.url,
                                      expiresAt: result.expires_at,
                                    }),
                                },
                              )
                            }
                          >
                            <Link2 className="h-3.5 w-3.5" aria-hidden />
                          </Button>
                          {can('storage:delete') && (
                            <Button
                              size="icon-sm"
                              variant="ghost"
                              aria-label={`Delete ${object.filename}`}
                              onClick={() => setConfirmDelete(object.id)}
                            >
                              <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardBody>
      </Card>

      <Modal
        open={presigned !== null}
        onClose={() => setPresigned(null)}
        title="Temporary download link"
        description="Anyone with this link can download the object until it expires. It carries its own authority — no sign-in required."
        size="md"
        footer={
          <Button variant="secondary" onClick={() => setPresigned(null)}>
            Done
          </Button>
        }
      >
        <div className="space-y-3">
          <textarea
            readOnly
            rows={3}
            aria-label="Presigned URL"
            className="w-full rounded-lg border border-subtle bg-surface-hover p-3 font-mono text-xs"
            value={presigned?.url ?? ''}
            onFocus={(event) => event.currentTarget.select()}
          />
          <p className="text-xs text-faint">
            Expires {presigned ? formatRelativeTime(presigned.expiresAt) : ''}. Treat it like a
            credential: it grants access to this object to whoever holds it.
          </p>
        </div>
      </Modal>

      <ConfirmDialog
        open={confirmDelete !== null}
        onClose={() => setConfirmDelete(null)}
        onConfirm={() => {
          if (confirmDelete) remove.mutate({ objectId: confirmDelete, hard: true });
          setConfirmDelete(null);
        }}
        title="Delete this object?"
        description="The bytes are removed from the storage backend. This cannot be undone."
        confirmLabel="Delete permanently"
        destructive
        loading={remove.isPending}
      />
    </div>
  );
}
