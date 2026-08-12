// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { Activity, Filter, Pause, ScrollText } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  ErrorState,
  Input,
  KeyValue,
  Skeleton,
} from '@/components/ui';
import { ExecConsole } from '@/components/containers/ExecConsole';
// Static, not lazy: the page it lives on is already route-split, so the
// emulator is not in the initial bundle either way, and a lazy boundary inside
// a tab makes the first switch feel broken.
import { Terminal } from '@/components/containers/Terminal';
import { LogViewer, Sparkline, TabBar, TabPanel } from '@/components/ui/controls';
import { usePermission } from '@/hooks/use-auth';
import { useContainerStats } from '@/hooks/use-control';
import { useContainer, useContainerLogs, useSystemInfo } from '@/hooks/use-platform';
import { formatBytes, formatDateTime } from '@/lib/utils';

export default function ContainerDetailPage() {
  const { containerId = '' } = useParams();
  const [consoleTab, setConsoleTab] = useState<'command' | 'shell'>('command');
  const [tail, setTail] = useState(200);
  const [live, setLive] = useState(false);
  const [follow, setFollow] = useState(true);
  const [filter, setFilter] = useState('');
  const [statsLive, setStatsLive] = useState(false);
  const { can } = usePermission();
  const { data: system } = useSystemInfo();
  const terminalsEnabled = system?.features?.terminal !== false;

  const { data: container, isLoading, isError, refetch } = useContainer(containerId);
  const { data: logs, isFetching: logsFetching } = useContainerLogs(containerId, tail, live);
  const { data: stats } = useContainerStats(containerId, statsLive);

  // A short rolling window for the sparklines. Held in component state rather
  // than fetched: the API exposes a point-in-time sample, not a series.
  const [cpuSeries, setCpuSeries] = useState<number[]>([]);
  const [memSeries, setMemSeries] = useState<number[]>([]);
  useEffect(() => {
    if (!stats) return;
    setCpuSeries((current) => [...current, stats.cpu_percent ?? 0].slice(-40));
    setMemSeries((current) => [...current, stats.memory_percent ?? 0].slice(-40));
  }, [stats]);

  // React Router reuses this element when only the param changes, so navigating
  // container A → B kept A's samples and seeded B's graph with them. Clear on
  // every id change. (`ExecConsole` is keyed instead — see below.)
  useEffect(() => {
    setCpuSeries([]);
    setMemSeries([]);
  }, [containerId]);

  if (isLoading) return <Skeleton className="h-96" />;
  if (isError || !container) {
    return <ErrorState title="Container not found" onRetry={() => void refetch()} />;
  }

  return (
    <div className="space-y-5">
      <PageHeader
        breadcrumbs={[{ label: 'Containers', to: '/containers' }, { label: container.name }]}
        title={container.name}
        description={
          <div className="flex flex-wrap items-center gap-2">
            <Badge
              tone={container.state === 'running' ? 'success' : container.state === 'paused' ? 'info' : 'neutral'}
              dot
            >
              {container.state}
            </Badge>
            <span className="font-mono text-xs text-faint">{container.short_id}</span>
            {container.managed && <Badge tone="accent">CyberForge managed</Badge>}
          </div>
        }
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <ScrollText className="h-4 w-4" aria-hidden /> Logs
            </CardTitle>
            <div className="flex items-center gap-2">
              <select
                value={tail}
                onChange={(event) => setTail(Number(event.target.value))}
                aria-label="Number of log lines"
                className="h-7 rounded-md border border-subtle bg-surface-raised px-2 text-[0.6875rem]"
              >
                {[100, 200, 500, 1000, 2000].map((value) => (
                  <option key={value} value={value}>
                    {value} lines
                  </option>
                ))}
              </select>
              <Button
                size="sm"
                variant={live ? 'primary' : 'secondary'}
                onClick={() => setLive((value) => !value)}
                aria-pressed={live}
                leftIcon={live ? <Pause className="h-3.5 w-3.5" /> : undefined}
              >
                {live ? 'Live' : 'Follow'}
              </Button>
            </div>
          </CardHeader>
          <CardBody className="space-y-2">
            <div className="flex items-center gap-2">
              <Input
                aria-label="Filter log lines"
                className="flex-1 font-mono text-xs"
                leftIcon={<Filter className="h-3.5 w-3.5" />}
                placeholder="Filter lines…"
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
              />
              {!follow && (
                <Button size="sm" variant="ghost" onClick={() => setFollow(true)}>
                  Jump to latest
                </Button>
              )}
            </div>
            <LogViewer
              lines={logs?.lines ?? []}
              follow={follow}
              onFollowChange={setFollow}
              filter={filter}
              emptyMessage={logsFetching ? 'Loading logs…' : 'No log output.'}
            />
            {logs?.truncated && (
              <p className="border-t border-subtle px-4 py-2 text-[0.625rem] text-faint">
                Showing the most recent {logs.tail} lines. Increase the limit to see more.
              </p>
            )}
          </CardBody>
        </Card>

        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Activity className="h-4 w-4" aria-hidden /> Live resources
              </CardTitle>
              <Button
                size="sm"
                variant={statsLive ? 'primary' : 'secondary'}
                aria-pressed={statsLive}
                onClick={() => setStatsLive((value) => !value)}
              >
                {statsLive ? 'Sampling' : 'Sample'}
              </Button>
            </CardHeader>
            <CardBody className="space-y-3">
              {!statsLive && !stats && (
                <p className="text-xs text-faint">
                  Off by default — polling stats keeps the Docker engine busy, so it starts only
                  when you ask for it.
                </p>
              )}
              {stats && (
                <>
                  <div>
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="text-faint">CPU</span>
                      <span className="font-mono">{(stats.cpu_percent ?? 0).toFixed(1)}%</span>
                    </div>
                    <div className="text-accent">
                      <Sparkline values={cpuSeries} max={100} label="CPU percent" />
                    </div>
                  </div>
                  <div>
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="text-faint">Memory</span>
                      <span className="font-mono">
                        {(stats.memory_percent ?? 0).toFixed(1)}%
                      </span>
                    </div>
                    <div className="text-info">
                      <Sparkline values={memSeries} max={100} label="Memory percent" />
                    </div>
                  </div>
                </>
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Details</CardTitle>
            </CardHeader>
            <CardBody>
              <dl className="space-y-0.5">
                <KeyValue label="Image">{container.image}</KeyValue>
                <KeyValue label="Status">{container.status}</KeyValue>
                <KeyValue label="Health">{container.health ?? '—'}</KeyValue>
                <KeyValue label="Restarts">{container.restart_count}</KeyValue>
                <KeyValue label="Exit code">{container.exit_code ?? '—'}</KeyValue>
                <KeyValue label="Restart policy">{container.restart_policy ?? '—'}</KeyValue>
                <KeyValue label="Created">{formatDateTime(container.created_at)}</KeyValue>
                <KeyValue label="Started">{formatDateTime(container.started_at)}</KeyValue>
                <KeyValue label="Memory limit">
                  {formatBytes(container.resource_limits['memory_bytes'] as number | null)}
                </KeyValue>
              </dl>
            </CardBody>
          </Card>

          {Object.keys(container.environment).length > 0 && (
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Environment</CardTitle>
                  <p className="mt-0.5 text-[0.625rem] text-faint">
                    Credential-looking values are masked by the server.
                  </p>
                </div>
              </CardHeader>
              <CardBody className="max-h-56 overflow-y-auto">
                <dl className="space-y-0.5">
                  {Object.entries(container.environment).map(([key, value]) => (
                    <KeyValue key={key} label={key}>
                      <span className="font-mono">{value || '(empty)'}</span>
                    </KeyValue>
                  ))}
                </dl>
              </CardBody>
            </Card>
          )}

          {container.mounts.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle>Mounts</CardTitle>
              </CardHeader>
              <CardBody>
                <ul className="space-y-2">
                  {container.mounts.map((mount) => (
                    <li key={mount.destination} className="text-[0.6875rem]">
                      <p className="truncate font-mono text-content">{mount.destination}</p>
                      <p className="truncate text-faint">
                        {mount.type} · {mount.mode} · {mount.source}
                      </p>
                    </li>
                  ))}
                </ul>
              </CardBody>
            </Card>
          )}
        </div>
      </div>


      {can('container:exec') && (
        <Card>
          <CardHeader>
            <CardTitle>Console</CardTitle>
          </CardHeader>
          <CardBody className="space-y-3">
            <TabBar
              idBase="console"
              active={consoleTab}
              onChange={setConsoleTab}
              tabs={[
                { id: 'command', label: 'Command' },
                { id: 'shell', label: 'Shell' },
              ]}
            />
            {/* Both are keyed on the container so navigating A → B remounts
                them. Without the key, React Router reuses the element and A's
                history stays on screen under B's name. */}
            <TabPanel idBase="console" id={consoleTab}>
              {consoleTab === 'command' ? (
                <ExecConsole
                  key={containerId}
                  containerId={containerId}
                  containerName={container.name}
                  running={container.state === 'running'}
                />
              ) : (
                <Terminal
                  key={containerId}
                  containerId={containerId}
                  containerName={container.name}
                  disabledMessage={
                    container.state !== 'running'
                      ? 'The container is not running, so there is nothing to attach a shell to.'
                      : terminalsEnabled
                        ? undefined
                        : 'Interactive terminals are disabled on this server. The Command tab still works.'
                  }
                />
              )}
            </TabPanel>
          </CardBody>
        </Card>
      )}
    </div>
  );
}
