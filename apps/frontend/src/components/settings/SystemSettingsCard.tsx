// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Runtime system settings and host-resource history.
 *
 * Only settings the server marks editable are writable here; the rest are
 * shown read-only so an operator can see the effective value without hunting
 * through `.env`. Settings that only take effect after a restart say so, since
 * silently applying nothing is worse than refusing.
 */

import { useState } from 'react';
import { Gauge, Settings2 } from 'lucide-react';
import type { SystemSetting } from '@cyberforge/shared-types';

import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  EmptyState,
  Select,
  Skeleton,
} from '@/components/ui';
import { Sparkline } from '@/components/ui/controls';
import { useResourceHistory, useSystemSettings, useUpdateSystemSetting } from '@/hooks/use-control';
import { formatBytes } from '@/lib/utils';

function SettingRow({ setting }: { setting: SystemSetting }) {
  const update = useUpdateSystemSetting();
  const original = JSON.stringify(setting.value, null, 2);
  const [draft, setDraft] = useState(original);
  const [error, setError] = useState<string | null>(null);

  const dirty = draft !== original;

  const save = () => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(draft);
    } catch {
      // Rejected here rather than sent: a malformed body would come back as a
      // 422 with a less specific message than "this is not valid JSON".
      setError('Not valid JSON.');
      return;
    }
    setError(null);
    update.mutate({ key: setting.key, value: parsed });
  };

  return (
    <div className="px-5 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <code className="font-mono text-xs">{setting.key}</code>
            <Badge tone="neutral">{setting.category}</Badge>
            {setting.is_public && <Badge tone="info">public</Badge>}
          </div>
          {setting.description && (
            <p className="mt-0.5 text-xs text-faint">{setting.description}</p>
          )}
        </div>
        {dirty && (
          <div className="flex shrink-0 gap-2">
            <Button size="sm" variant="ghost" onClick={() => { setDraft(original); setError(null); }}>
              Reset
            </Button>
            <Button size="sm" variant="primary" loading={update.isPending} onClick={save}>
              Save
            </Button>
          </div>
        )}
      </div>

      <textarea
        aria-label={`Value for ${setting.key}`}
        rows={Math.min(draft.split('\n').length, 8)}
        className="mt-2 w-full rounded-lg border border-subtle bg-surface-hover p-2 font-mono text-xs"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        spellCheck={false}
      />
      {error && <p className="mt-1 text-xs text-danger">{error}</p>}
    </div>
  );
}

export function SystemSettingsCard() {
  const [category, setCategory] = useState('');
  const { data: settings, isLoading } = useSystemSettings(category || undefined);

  const categories = [...new Set((settings ?? []).map((s) => s.category).filter(Boolean))];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Settings2 className="h-4 w-4" aria-hidden /> System settings
        </CardTitle>
        {categories.length > 1 && (
          <Select
            aria-label="Filter by category"
            className="w-44"
            value={category}
            onChange={(event) => setCategory(event.target.value)}
          >
            <option value="">All categories</option>
            {categories.map((entry) => (
              <option key={String(entry)} value={String(entry)}>
                {String(entry)}
              </option>
            ))}
          </Select>
        )}
      </CardHeader>

      <CardBody className="p-0">
        {isLoading ? (
          <div className="p-5">
            <Skeleton className="h-24" />
          </div>
        ) : !settings?.length ? (
          <EmptyState
            icon={<Settings2 className="h-6 w-6" />}
            title="No runtime settings"
            description="Everything is configured through environment variables. See .env.example."
          />
        ) : (
          <div className="divide-y divide-[var(--color-border-subtle)]">
            {settings.map((setting) => (
              <SettingRow key={setting.key} setting={setting} />
            ))}
          </div>
        )}
      </CardBody>
    </Card>
  );
}

const WINDOWS = [
  { value: 1, label: 'Last hour' },
  { value: 6, label: 'Last 6 hours' },
  { value: 24, label: 'Last 24 hours' },
  { value: 168, label: 'Last week' },
];

export function ResourceHistoryCard() {
  const [hours, setHours] = useState(6);
  const { data: samples, isLoading } = useResourceHistory(hours);

  const series = samples ?? [];
  const cpu = series.map((s) => s.cpu_percent);
  const memory = series.map((s) => s.memory_percent);
  const labs = series.map((s) => s.labs_running);
  const latest = series.at(-1);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Gauge className="h-4 w-4" aria-hidden /> Resource history
        </CardTitle>
        <Select
          aria-label="Time window"
          className="w-40"
          value={hours}
          onChange={(event) => setHours(Number(event.target.value))}
        >
          {WINDOWS.map((window) => (
            <option key={window.value} value={window.value}>
              {window.label}
            </option>
          ))}
        </Select>
      </CardHeader>

      <CardBody className="space-y-4">
        {isLoading ? (
          <Skeleton className="h-32" />
        ) : series.length < 2 ? (
          <p className="text-sm text-faint">
            Not enough samples yet. History is opt-in — set{' '}
            <code className="font-mono text-xs">CYBERFORGE_RESOURCE_HISTORY_ENABLED=true</code> to
            record it. An idle server does no periodic work by default.
          </p>
        ) : (
          <>
            <div>
              <div className="mb-1 flex justify-between text-xs">
                <span className="text-faint">CPU</span>
                <span className="font-mono">{(latest?.cpu_percent ?? 0).toFixed(1)}%</span>
              </div>
              <div className="text-accent">
                <Sparkline values={cpu} max={100} label="CPU percent" />
              </div>
            </div>

            <div>
              <div className="mb-1 flex justify-between text-xs">
                <span className="text-faint">Memory</span>
                <span className="font-mono">
                  {formatBytes(latest?.memory_used_bytes ?? 0)} (
                  {(latest?.memory_percent ?? 0).toFixed(1)}%)
                </span>
              </div>
              <div className="text-info">
                <Sparkline values={memory} max={100} label="Memory percent" />
              </div>
            </div>

            <div>
              <div className="mb-1 flex justify-between text-xs">
                <span className="text-faint">Running labs</span>
                <span className="font-mono">{latest?.labs_running ?? 0}</span>
              </div>
              <div className="text-success">
                <Sparkline values={labs} label="Running labs" />
              </div>
            </div>

            <p className="text-xs text-faint">
              {series.length} samples over the selected window.
            </p>
          </>
        )}
      </CardBody>
    </Card>
  );
}
