// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useState } from 'react';
import { Activity, ShieldAlert, ShieldX } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  ErrorState,
  Input,
  Skeleton,
  Stat,
} from '@/components/ui';
import { useAuditLog, useAuditStats } from '@/hooks/use-platform';
import { formatDateTime, humanize } from '@/lib/utils';

const RESULT_TONE = {
  success: 'success',
  failure: 'warning',
  denied: 'danger',
} as const;

export default function ActivityPage() {
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [resultFilter, setResultFilter] = useState('');

  const { data: stats } = useAuditStats();
  const { data, isLoading, isError, refetch } = useAuditLog({
    page,
    page_size: 50,
    sort: '-created_at',
    ...(search ? { q: search } : {}),
    ...(resultFilter ? { result: resultFilter } : {}),
  });

  return (
    <div className="space-y-5">
      <PageHeader
        title="Activity"
        description="The append-only audit trail. Entries are never modified or deleted through the API."
      />

      {stats && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Events (24h)" value={stats.total_last_24h} icon={<Activity className="h-4 w-4" />} />
          <Stat
            label="Failures (24h)"
            value={stats.failures_last_24h}
            tone={stats.failures_last_24h ? 'warning' : 'neutral'}
            icon={<ShieldAlert className="h-4 w-4" />}
          />
          <Stat
            label="Denied (24h)"
            value={stats.denied_last_24h}
            tone={stats.denied_last_24h ? 'danger' : 'neutral'}
            icon={<ShieldX className="h-4 w-4" />}
            hint="Authorisation refusals"
          />
          <Stat
            label="Top action"
            value={<span className="text-sm">{humanize(stats.top_actions[0]?.action ?? '—')}</span>}
            hint={stats.top_actions[0] ? `${stats.top_actions[0].count} occurrences` : undefined}
          />
        </div>
      )}

      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-52 flex-1">
          <Input
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(1);
            }}
            placeholder="Search by action, actor or resource…"
            aria-label="Search the audit trail"
          />
        </div>
        <div className="flex gap-1.5">
          {['', 'success', 'failure', 'denied'].map((value) => (
            <button
              key={value || 'all'}
              type="button"
              onClick={() => {
                setResultFilter(value);
                setPage(1);
              }}
            >
              <Badge tone={resultFilter === value ? 'accent' : 'neutral'}>
                {value ? humanize(value) : 'All'}
              </Badge>
            </button>
          ))}
        </div>
      </div>

      {isLoading ? (
        <Skeleton className="h-96" />
      ) : isError ? (
        <ErrorState title="Could not load the audit trail" onRetry={() => void refetch()} />
      ) : !data?.items.length ? (
        <Card>
          <EmptyState
            icon={<Activity className="h-6 w-6" />}
            title="No matching events"
            description="Every sign-in, lab operation and permission denial is recorded here."
          />
        </Card>
      ) : (
        <>
          <Card>
            <CardBody className="p-0">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-subtle text-[0.625rem] uppercase tracking-wide text-faint">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">When</th>
                      <th className="px-4 py-2.5 font-medium">Actor</th>
                      <th className="px-4 py-2.5 font-medium">Action</th>
                      <th className="px-4 py-2.5 font-medium">Result</th>
                      <th className="px-4 py-2.5 font-medium">Resource</th>
                      <th className="px-4 py-2.5 font-medium">Detail</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--color-border-subtle)]">
                    {data.items.map((entry) => (
                      <tr key={entry.id} className="transition-colors hover:bg-surface-hover">
                        <td className="whitespace-nowrap px-4 py-2 text-faint">
                          {formatDateTime(entry.created_at)}
                        </td>
                        <td className="px-4 py-2">
                          <span className="font-medium">{entry.actor_username ?? 'system'}</span>
                          {entry.actor_role && (
                            <span className="ml-1 text-[0.625rem] text-faint">({entry.actor_role})</span>
                          )}
                        </td>
                        <td className="px-4 py-2 font-mono text-[0.6875rem]">{entry.action}</td>
                        <td className="px-4 py-2">
                          <Badge tone={RESULT_TONE[entry.result] ?? 'neutral'}>{entry.result}</Badge>
                        </td>
                        <td className="max-w-40 truncate px-4 py-2 text-muted">
                          {entry.resource_label || entry.resource_type || '—'}
                        </td>
                        <td className="max-w-72 truncate px-4 py-2 text-muted" title={entry.message ?? ''}>
                          {entry.message ?? '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </CardBody>
          </Card>

          {data.meta.pages > 1 && (
            <div className="flex items-center justify-between">
              <p className="text-xs text-faint">
                Page {data.meta.page} of {data.meta.pages} · {data.meta.total} events
              </p>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!data.meta.has_previous}
                  onClick={() => setPage((value) => value - 1)}
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!data.meta.has_next}
                  onClick={() => setPage((value) => value + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
