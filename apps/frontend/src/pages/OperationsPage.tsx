// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useState } from 'react';
import { ListChecks, RefreshCw, ScanLine, XCircle } from 'lucide-react';

import { severityClass } from '@/components/findings/severity';
import { Drawer } from '@/components/ui/controls';
import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  EmptyState,
  Input,
  KeyValue,
  Select,
  Skeleton,
  Stat,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import {
  useCancelJob,
  useImageScans,
  useJobStats,
  useJobs,
  useRetryJob,
  useScanImage,
} from '@/hooks/use-enterprise';
import { useJob, useQueueScanAsync } from '@/hooks/use-control';
import { formatRelativeTime } from '@/lib/utils';

const JOB_STATUS_TONE: Record<string, 'neutral' | 'success' | 'warning' | 'danger' | 'info'> = {
  pending: 'neutral',
  running: 'info',
  succeeded: 'success',
  failed: 'warning',
  dead: 'danger',
  cancelled: 'neutral',
};

function JobsPanel() {
  const [status, setStatus] = useState('');
  const [inspecting, setInspecting] = useState<string | null>(null);
  const { data: stats, isLoading: statsLoading } = useJobStats();
  const { data: jobs } = useJobs({ status: status || undefined });
  const retry = useRetryJob();
  const cancel = useCancelJob();
  const { can } = usePermission();
  const canManage = can('job:manage');

  return (
    <>
      {statsLoading ? (
        <Skeleton className="mb-6 h-24 w-full" />
      ) : (
        stats && (
          <div className="mb-6 grid gap-4 sm:grid-cols-3 lg:grid-cols-6">
            <Stat label="Pending" value={stats.pending} />
            <Stat label="Running" value={stats.running} tone="info" />
            <Stat label="Succeeded" value={stats.succeeded} tone="success" />
            <Stat label="Failed" value={stats.failed} tone="warning" />
            <Stat label="Dead" value={stats.dead} tone={stats.dead ? 'danger' : 'neutral'} />
            <Stat
              label="Worker"
              value={stats.worker_running ? 'running' : 'stopped'}
              tone={stats.worker_running ? 'success' : 'warning'}
              hint={
                stats.worker_running
                  ? undefined
                  : 'Set CYBERFORGE_JOBS_RUN_IN_API=true or run a worker container'
              }
            />
          </div>
        )
      )}

      <Card>
        <CardHeader>
          <CardTitle>Jobs</CardTitle>
          <Select
            aria-label="Filter by status"
            className="w-40"
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          >
            <option value="">All statuses</option>
            {Object.keys(JOB_STATUS_TONE).map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </CardHeader>

        {jobs && jobs.items.length === 0 ? (
          <CardBody>
            <EmptyState
              icon={<ListChecks className="h-6 w-6" />}
              title="Nothing queued"
              description="Recurring maintenance is scheduled at startup; on-demand work appears here as it is enqueued."
            />
          </CardBody>
        ) : (
          <div className="divide-y divide-subtle">
            {jobs?.items.map((job) => (
              <div key={job.id} className="flex flex-wrap items-center gap-3 px-4 py-3 text-sm">
                <Badge tone={JOB_STATUS_TONE[job.status] ?? 'neutral'}>{job.status}</Badge>
                <span className="font-mono text-xs">{job.kind}</span>

                <span className="text-xs text-faint">
                  attempt {job.attempts}/{job.max_attempts}
                </span>

                {job.duration_ms !== null && (
                  <span className="text-xs text-faint">{job.duration_ms} ms</span>
                )}

                <button
                  type="button"
                  className="ml-auto text-xs text-faint underline-offset-2 hover:underline"
                  onClick={() => setInspecting(job.id)}
                >
                  {formatRelativeTime(job.created_at)}
                </button>

                {job.last_error && (
                  <p className="w-full truncate font-mono text-xs text-danger">{job.last_error}</p>
                )}

                {canManage && (job.status === 'failed' || job.status === 'dead') && (
                  <Button
                    size="sm"
                    leftIcon={<RefreshCw className="h-3.5 w-3.5" />}
                    loading={retry.isPending}
                    onClick={() => retry.mutate(job.id)}
                  >
                    Retry
                  </Button>
                )}
                {canManage && job.status === 'pending' && (
                  <Button
                    size="sm"
                    variant="ghost"
                    leftIcon={<XCircle className="h-3.5 w-3.5" />}
                    onClick={() => cancel.mutate(job.id)}
                  >
                    Cancel
                  </Button>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>

      <JobDetailDrawer jobId={inspecting} onClose={() => setInspecting(null)} />
    </>
  );
}

function JobDetailDrawer({ jobId, onClose }: { jobId: string | null; onClose: () => void }) {
  const { data: job } = useJob(jobId ?? undefined);
  if (!jobId) return null;

  return (
    <Drawer open onClose={onClose} width="lg" title={job?.kind ?? 'Loading…'}>
      {!job ? (
        <Skeleton className="h-40" />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <Badge tone={JOB_STATUS_TONE[job.status] ?? 'neutral'}>{job.status}</Badge>
            <Badge tone="neutral">priority {job.priority}</Badge>
            <Badge tone="neutral">
              attempt {job.attempts}/{job.max_attempts}
            </Badge>
          </div>

          <dl>
            <KeyValue label="Queued">{formatRelativeTime(job.created_at)}</KeyValue>
            <KeyValue label="Runs after">{formatRelativeTime(job.run_after)}</KeyValue>
            <KeyValue label="Started">
              {job.started_at ? formatRelativeTime(job.started_at) : '—'}
            </KeyValue>
            <KeyValue label="Finished">
              {job.finished_at ? formatRelativeTime(job.finished_at) : '—'}
            </KeyValue>
            <KeyValue label="Duration">{job.duration_ms != null ? `${job.duration_ms} ms` : '—'}</KeyValue>
          </dl>

          {job.last_error && (
            <div>
              <p className="mb-1 text-xs font-medium text-danger">Last error</p>
              <pre className="overflow-auto rounded-lg border border-danger/30 bg-danger-soft p-3 font-mono text-xs text-danger">
                {job.last_error}
              </pre>
            </div>
          )}

          <div>
            <p className="mb-1 text-xs font-medium text-muted">Result</p>
            <pre className="max-h-64 overflow-auto rounded-lg border border-subtle bg-surface-hover p-3 font-mono text-xs">
              {JSON.stringify(job.result ?? {}, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </Drawer>
  );
}

function ScansPanel() {
  const [reference, setReference] = useState('');
  const { data: scans } = useImageScans();
  const scan = useScanImage();
  const queueScan = useQueueScanAsync();
  const { can } = usePermission();
  const canScan = can('scan:run');

  return (
    <Card>
      <CardHeader>
        <CardTitle>Image vulnerability scans</CardTitle>
      </CardHeader>
      <CardBody className="space-y-4">
        {canScan && (
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              if (!reference.trim()) return;
              scan.mutate({ reference: reference.trim() });
            }}
          >
            <Input
              aria-label="Image reference"
              className="flex-1"
              placeholder="nginx:1.27-alpine"
              value={reference}
              onChange={(event) => setReference(event.target.value)}
            />
            <Button
              type="submit"
              variant="primary"
              leftIcon={<ScanLine className="h-4 w-4" />}
              loading={scan.isPending}
            >
              Scan
            </Button>
            <Button
              type="button"
              loading={queueScan.isPending}
              disabled={!reference.trim()}
              onClick={() => queueScan.mutate({ reference: reference.trim() })}
            >
              Queue
            </Button>
          </form>
        )}

        <p className="text-xs text-faint">
          Uses Trivy when it is installed. A fresh cached result is reused unless you force a
          rescan — scanning is slow and the answer does not change for the same digest. With no
          scanner present the result is recorded as <code className="font-mono">unavailable</code>{' '}
          rather than failing, so scanning stays advisory unless a blocking severity is configured.
        </p>

        {scans?.length === 0 && (
          <EmptyState
            icon={<ScanLine className="h-6 w-6" />}
            title="No scans recorded"
            description="Scan an image reference to see its known vulnerabilities."
          />
        )}

        <ul className="space-y-2">
          {scans?.map((entry) => (
            <li key={entry.id} className="rounded-lg border border-subtle px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs">{entry.reference}</span>
                <Badge tone={entry.status === 'completed' ? 'success' : 'warning'}>
                  {entry.status}
                </Badge>
                {entry.status === 'completed' && (
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs uppercase ring-1 ring-inset ${severityClass(entry.worst_severity)}`}
                  >
                    worst: {entry.worst_severity}
                  </span>
                )}
                <span className="ml-auto text-xs text-faint">
                  {entry.scanned_at ? formatRelativeTime(entry.scanned_at) : '—'}
                </span>
              </div>

              {entry.status === 'completed' && (
                <p className="mt-1 text-xs text-muted">
                  {entry.critical_count} critical · {entry.high_count} high ·{' '}
                  {entry.medium_count} medium · {entry.low_count} low ({entry.total_count} total)
                </p>
              )}

              {entry.status_message && (
                <p className="mt-1 text-xs text-faint">{entry.status_message}</p>
              )}
            </li>
          ))}
        </ul>
      </CardBody>
    </Card>
  );
}

export default function OperationsPage() {
  const { can } = usePermission();
  const canReadScans = can('scan:read');

  return (
    <>
      <PageHeader
        title="Operations"
        description="Background work and container-image vulnerability scanning."
      />

      <JobsPanel />

      {canReadScans && (
        <div className="mt-6">
          <ScansPanel />
        </div>
      )}
    </>
  );
}
