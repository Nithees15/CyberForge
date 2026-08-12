// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  Container,
  Cpu,
  FlaskConical,
  HardDrive,
  MemoryStick,
  Moon,
  Network,
  Play,
  Puzzle,
  RefreshCw,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  EmptyState,
  ErrorState,
  KeyValue,
  Meter,
  Skeleton,
  Stat,
} from '@/components/ui';
import { useDashboard } from '@/hooks/use-platform';
import { formatBytes, formatDuration, formatPercent, formatRelativeTime } from '@/lib/utils';

const SERVICE_TONE = {
  up: 'success',
  degraded: 'warning',
  down: 'danger',
  disabled: 'neutral',
} as const;

function DashboardSkeleton() {
  return (
    <div className="space-y-5" aria-hidden>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => (
          <Card key={i} className="p-4">
            <Skeleton className="mb-3 h-3 w-20" />
            <Skeleton className="h-7 w-14" />
          </Card>
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="p-5 lg:col-span-2">
          <Skeleton className="mb-4 h-4 w-32" />
          <Skeleton className="h-40" />
        </Card>
        <Card className="p-5">
          <Skeleton className="mb-4 h-4 w-24" />
          <Skeleton className="h-40" />
        </Card>
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const { data, isLoading, isError, refetch, isFetching } = useDashboard();

  if (isLoading) return <DashboardSkeleton />;
  if (isError || !data) {
    return (
      <ErrorState
        title="Could not load the dashboard"
        description="The API did not respond. Check that the backend is running and reachable."
        onRetry={() => void refetch()}
      />
    );
  }

  const { resources, labs, containers, services, recent_activity: activity, availability } = data;
  const running = labs['running'] ?? 0;
  const sleeping = labs['sleeping'] ?? 0;
  const errored = labs['error'] ?? 0;
  const primaryDisk = resources.disks[0];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Dashboard"
        description="Platform status, resource headroom and recent activity."
        actions={
          <Button
            variant="ghost"
            size="sm"
            leftIcon={<RefreshCw className={isFetching ? 'h-4 w-4 animate-spin' : 'h-4 w-4'} />}
            onClick={() => void refetch()}
          >
            Refresh
          </Button>
        }
      />

      {/* Capacity warning — surfaced before anything else, because it blocks
          the primary action of the whole platform. */}
      {!availability.can_start_lab && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-xl border border-warning/40 bg-warning-soft px-4 py-3"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />
          <div>
            <p className="text-sm font-medium text-warning">Not enough capacity to start a lab</p>
            <p className="mt-0.5 text-xs text-muted">{availability.reason}</p>
          </div>
        </div>
      )}

      {/* Headline counters */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat
          label="Running labs"
          value={running}
          tone={running > 0 ? 'success' : 'neutral'}
          icon={<Play className="h-4 w-4" />}
          hint={`${data.labs_total} defined in total`}
        />
        <Stat
          label="Sleeping labs"
          value={sleeping}
          tone={sleeping > 0 ? 'info' : 'neutral'}
          icon={<Moon className="h-4 w-4" />}
          hint="CPU released, memory retained"
        />
        <Stat
          label="Containers"
          value={containers['running'] ?? 0}
          icon={<Container className="h-4 w-4" />}
          hint={`${containers['total'] ?? 0} total on this host`}
        />
        <Stat
          label="Networks"
          value={data.networks_total}
          icon={<Network className="h-4 w-4" />}
          hint={`${data.plugins_active} plugin(s) active`}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        {/* Resources */}
        <Card className="lg:col-span-2">
          <CardHeader>
            <div>
              <CardTitle>Host resources</CardTitle>
              <p className="mt-0.5 text-xs text-muted">
                Sampled on demand
                {resources.cached && ' · served from a short-lived cache'}
                {resources.cpu.warming_up && ' · CPU is a since-boot average until the next sample'}
              </p>
            </div>
            <Badge tone="neutral">{resources.platform ?? 'unknown'}</Badge>
          </CardHeader>

          <CardBody className="space-y-5">
            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <span className="flex items-center gap-1.5 text-muted">
                  <Cpu className="h-3.5 w-3.5" aria-hidden /> CPU
                </span>
                <span className="font-medium tabular-nums">
                  {formatPercent(resources.cpu.percent, 1)}
                  <span className="ml-1.5 text-faint">
                    {resources.cpu.count_logical} core
                    {resources.cpu.count_logical === 1 ? '' : 's'}
                  </span>
                </span>
              </div>
              <Meter value={resources.cpu.percent} label="CPU utilisation" />
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <span className="flex items-center gap-1.5 text-muted">
                  <MemoryStick className="h-3.5 w-3.5" aria-hidden /> Memory
                </span>
                <span className="font-medium tabular-nums">
                  {formatBytes(resources.memory.used_bytes)} / {formatBytes(resources.memory.total_bytes)}
                </span>
              </div>
              <Meter value={resources.memory.percent} label="Memory utilisation" />
            </div>

            {primaryDisk && (
              <div>
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <span className="flex items-center gap-1.5 text-muted">
                    <HardDrive className="h-3.5 w-3.5" aria-hidden /> Disk ({primaryDisk.path})
                  </span>
                  <span className="font-medium tabular-nums">
                    {formatBytes(primaryDisk.used_bytes)} / {formatBytes(primaryDisk.total_bytes)}
                  </span>
                </div>
                <Meter value={primaryDisk.percent} label="Disk utilisation" />
              </div>
            )}

            <dl className="grid grid-cols-2 gap-x-6 border-t border-subtle pt-3 sm:grid-cols-4">
              <KeyValue label="Backend RSS">{formatBytes(resources.process.rss_bytes)}</KeyValue>
              <KeyValue label="Uptime">{formatDuration(resources.process.uptime_seconds)}</KeyValue>
              <KeyValue label="Free memory">{availability.memory_available_mb} MB</KeyValue>
              <KeyValue label="Free CPU">{availability.cpu_cores_available.toFixed(1)} cores</KeyValue>
            </dl>
          </CardBody>
        </Card>

        {/* Dependency health */}
        <Card>
          <CardHeader>
            <CardTitle>Services</CardTitle>
          </CardHeader>
          <CardBody className="space-y-2.5">
            {services.map((service) => (
              <div key={service.name} className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-medium">{service.name}</p>
                  {service.detail && (
                    <p className="mt-0.5 text-[0.6875rem] leading-snug text-faint">{service.detail}</p>
                  )}
                </div>
                <Badge
                  tone={SERVICE_TONE[service.status as keyof typeof SERVICE_TONE] ?? 'neutral'}
                  dot
                  className="shrink-0"
                >
                  {service.status}
                </Badge>
              </div>
            ))}
          </CardBody>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        {/* Activity feed */}
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Recent activity</CardTitle>
            <Link to="/activity" className="text-xs text-accent hover:underline">
              View audit trail
            </Link>
          </CardHeader>
          <CardBody className="p-0">
            {activity.length === 0 ? (
              <EmptyState
                icon={<Activity className="h-6 w-6" />}
                title="Nothing has happened yet"
                description="Lab, container and network operations will appear here as they occur."
              />
            ) : (
              <ul className="divide-y divide-[var(--color-border-subtle)]">
                {activity.map((item) => (
                  <li key={item.id} className="flex items-start gap-3 px-5 py-3">
                    <span
                      className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${
                        item.severity === 'warning'
                          ? 'bg-warning'
                          : item.severity === 'error'
                            ? 'bg-danger'
                            : 'bg-accent'
                      }`}
                      aria-hidden
                    />
                    <div className="min-w-0 flex-1">
                      <p className="text-xs text-content">{item.summary}</p>
                      <p className="mt-0.5 text-[0.625rem] text-faint">
                        {formatRelativeTime(item.created_at)}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>

        {/* Platform inventory */}
        <Card>
          <CardHeader>
            <CardTitle>Platform</CardTitle>
          </CardHeader>
          <CardBody>
            <dl className="space-y-0.5">
              <KeyValue label="Labs">{data.labs_total}</KeyValue>
              <KeyValue label="Snapshots">{data.snapshots_total}</KeyValue>
              <KeyValue label="Snapshot size">{formatBytes(data.snapshots_size_bytes)}</KeyValue>
              <KeyValue label="Object storage">{formatBytes(data.storage_bytes)}</KeyValue>
              <KeyValue label="Users">{data.users_total}</KeyValue>
              <KeyValue label="Active plugins">{data.plugins_active}</KeyValue>
            </dl>

            {errored > 0 && (
              <Link
                to="/labs?status=error"
                className="mt-4 flex items-center gap-2 rounded-lg border border-danger/40 bg-danger-soft px-3 py-2 text-xs text-danger transition-opacity hover:opacity-80"
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden />
                {errored} lab{errored === 1 ? '' : 's'} in an error state
              </Link>
            )}

            <div className="mt-4 flex flex-wrap gap-2">
              <Link to="/labs">
                <Button size="sm" variant="secondary" leftIcon={<FlaskConical className="h-3.5 w-3.5" />}>
                  Labs
                </Button>
              </Link>
              <Link to="/plugins">
                <Button size="sm" variant="ghost" leftIcon={<Puzzle className="h-3.5 w-3.5" />}>
                  Plugins
                </Button>
              </Link>
            </div>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
