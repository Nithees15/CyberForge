// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useState } from 'react';
import { Download, Eye, FileText, Plus, Trash2 } from 'lucide-react';
import type { ReportFormat, ReportKind } from '@cyberforge/shared-types';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Modal,
  Select,
  Skeleton,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useLabs } from '@/hooks/use-labs';
import { useDeleteReport, useGenerateReport, useReports } from '@/hooks/use-platform';
import { api } from '@/lib/api-client';
import { formatBytes, formatRelativeTime, humanize } from '@/lib/utils';

const KINDS: Array<{ value: ReportKind; label: string; description: string; needsLab: boolean }> = [
  {
    value: 'lab_summary',
    label: 'Lab summary',
    description: 'Configuration, services, networks, snapshots and events for one lab.',
    needsLab: true,
  },
  {
    value: 'system_status',
    label: 'System status',
    description: 'Platform health, lab inventory, host resources and storage usage.',
    needsLab: false,
  },
  {
    value: 'audit_trail',
    label: 'Audit trail',
    description: 'Security events over a time window.',
    needsLab: false,
  },
  {
    value: 'resource_usage',
    label: 'Resource usage',
    description: 'Host capacity, current utilisation and headroom.',
    needsLab: false,
  },
  {
    value: 'snapshot_inventory',
    label: 'Snapshot inventory',
    description: 'Every snapshot known to the platform.',
    needsLab: false,
  },
  {
    value: 'full_export',
    label: 'Full export',
    description: 'System status plus a complete lab inventory.',
    needsLab: false,
  },
];

const FORMATS: Array<{ value: ReportFormat; label: string; hint: string }> = [
  { value: 'markdown', label: 'Markdown', hint: 'Portable, diff-friendly, good for notes' },
  { value: 'html', label: 'HTML', hint: 'Self-contained — opens offline, ready to print' },
  { value: 'json', label: 'JSON', hint: 'Machine-readable, for further processing' },
];

function GenerateModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const generate = useGenerateReport();
  const { data: labs } = useLabs({ page_size: 100 });
  const [kind, setKind] = useState<ReportKind>('system_status');
  const [format, setFormat] = useState<ReportFormat>('markdown');
  const [labId, setLabId] = useState('');

  const selectedKind = KINDS.find((entry) => entry.value === kind)!;
  const canSubmit = !selectedKind.needsLab || Boolean(labId);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Generate a report"
      description="All three formats are rendered from the same document model, so their content always matches."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={generate.isPending}
            disabled={!canSubmit}
            onClick={() =>
              generate.mutate(
                {
                  kind,
                  format,
                  store: true,
                  ...(selectedKind.needsLab ? { lab_id: labId } : {}),
                },
                { onSuccess: () => onClose() },
              )
            }
          >
            Generate
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Select label="Report type" value={kind} onChange={(event) => setKind(event.target.value as ReportKind)}>
          {KINDS.map((entry) => (
            <option key={entry.value} value={entry.value}>
              {entry.label}
            </option>
          ))}
        </Select>
        <p className="-mt-2 text-xs text-faint">{selectedKind.description}</p>

        {selectedKind.needsLab && (
          <Select label="Lab" value={labId} onChange={(event) => setLabId(event.target.value)} required>
            <option value="">Select a lab…</option>
            {labs?.items.map((lab) => (
              <option key={lab.id} value={lab.id}>
                {lab.name}
              </option>
            ))}
          </Select>
        )}

        <Select
          label="Format"
          value={format}
          onChange={(event) => setFormat(event.target.value as ReportFormat)}
        >
          {FORMATS.map((entry) => (
            <option key={entry.value} value={entry.value}>
              {entry.label}
            </option>
          ))}
        </Select>
        <p className="-mt-2 text-xs text-faint">
          {FORMATS.find((entry) => entry.value === format)?.hint}
        </p>
      </div>
    </Modal>
  );
}

export default function ReportsPage() {
  const { can } = usePermission();
  const [generateOpen, setGenerateOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const { data, isLoading, isError, refetch } = useReports({ page_size: 50 });
  const remove = useDeleteReport();

  return (
    <div className="space-y-5">
      <PageHeader
        title="Reports"
        description="Generate Markdown, HTML or JSON summaries of labs, system state, resources and the audit trail."
        actions={
          can('report:create') && (
            <Button
              variant="primary"
              size="sm"
              leftIcon={<Plus className="h-4 w-4" />}
              onClick={() => setGenerateOpen(true)}
            >
              Generate report
            </Button>
          )
        }
      />

      {isLoading ? (
        <Skeleton className="h-64" />
      ) : isError ? (
        <ErrorState title="Could not load reports" onRetry={() => void refetch()} />
      ) : !data?.items.length ? (
        <Card>
          <EmptyState
            icon={<FileText className="h-6 w-6" />}
            title="No reports yet"
            description="Generate a system status report to see what CyberForge can produce."
            action={
              can('report:create') ? (
                <Button variant="primary" onClick={() => setGenerateOpen(true)}>
                  Generate your first report
                </Button>
              ) : undefined
            }
          />
        </Card>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {data.items.map((report) => (
            <Card key={report.id} className="flex flex-col">
              <CardBody className="flex-1">
                <div className="mb-2 flex items-start justify-between gap-2">
                  <h3 className="text-sm font-medium leading-snug">{report.title}</h3>
                  <Badge
                    tone={
                      report.status === 'ready' ? 'success' : report.status === 'failed' ? 'danger' : 'warning'
                    }
                  >
                    {report.status}
                  </Badge>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <Badge tone="neutral">{humanize(report.kind)}</Badge>
                  <Badge tone="accent">{report.format}</Badge>
                </div>
                <p className="mt-2.5 text-[0.625rem] text-faint">
                  {formatBytes(report.size_bytes)} · {formatRelativeTime(report.created_at)}
                  {report.duration_ms != null && ` · generated in ${report.duration_ms} ms`}
                </p>
                {report.status_message && (
                  <p className="mt-1.5 text-xs text-danger">{report.status_message}</p>
                )}
              </CardBody>

              <div className="flex items-center gap-1.5 border-t border-subtle px-4 py-2.5">
                <Button
                  size="sm"
                  variant="ghost"
                  leftIcon={<Eye className="h-3.5 w-3.5" />}
                  disabled={report.status !== 'ready'}
                  onClick={() =>
                    void api.openInNewTab(`/reports/${report.id}/download`, { inline: true })
                  }
                >
                  View
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  leftIcon={<Download className="h-3.5 w-3.5" />}
                  disabled={report.status !== 'ready'}
                  onClick={() =>
                    void api.download(
                      `/reports/${report.id}/download`,
                      `${report.title.replace(/\s+/g, '-').toLowerCase()}.${
                        report.format === 'markdown' ? 'md' : report.format
                      }`,
                    )
                  }
                >
                  Download
                </Button>
                {can('report:delete') && (
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    className="ml-auto"
                    aria-label={`Delete ${report.title}`}
                    onClick={() => setConfirmDelete(report.id)}
                  >
                    <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                  </Button>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      <GenerateModal open={generateOpen} onClose={() => setGenerateOpen(false)} />

      <ConfirmDialog
        open={confirmDelete !== null}
        onClose={() => setConfirmDelete(null)}
        onConfirm={() => {
          if (confirmDelete) remove.mutate(confirmDelete);
          setConfirmDelete(null);
        }}
        title="Delete this report?"
        description="The report record is removed. The stored artefact is retained in object storage."
        confirmLabel="Delete"
        destructive
        loading={remove.isPending}
      />
    </div>
  );
}
