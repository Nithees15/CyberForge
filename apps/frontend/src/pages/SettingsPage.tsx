// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { type FormEvent, useState } from 'react';
import { Cpu, KeyRound, Monitor, Moon, Sparkles, Sun, Trash2 } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  Input,
  KeyValue,
  Skeleton,
} from '@/components/ui';
import { ApiKeysCard } from '@/components/settings/ApiKeysCard';
import { ProfileCard } from '@/components/settings/ProfileCard';
import { ResourceHistoryCard, SystemSettingsCard } from '@/components/settings/SystemSettingsCard';
import { useChangePassword, usePermission, useRevokeSession, useSessions } from '@/hooks/use-auth';
import { useAIStatus, useSystemInfo, useUpdateInfo } from '@/hooks/use-platform';
import { useAuthStore, useThemeStore } from '@/lib/stores';
import { cn, formatDateTime, formatDuration, formatRelativeTime, humanize } from '@/lib/utils';

function AppearanceCard() {
  const { theme, setTheme } = useThemeStore();
  const options = [
    { value: 'dark' as const, label: 'Dark', icon: Moon },
    { value: 'light' as const, label: 'Light', icon: Sun },
  ];

  return (
    <Card>
      <CardHeader>
        <CardTitle>Appearance</CardTitle>
      </CardHeader>
      <CardBody>
        <div className="flex gap-2" role="radiogroup" aria-label="Theme">
          {options.map((option) => {
            const Icon = option.icon;
            const active = theme === option.value;
            return (
              <button
                key={option.value}
                type="button"
                role="radio"
                aria-checked={active}
                onClick={() => setTheme(option.value)}
                className={cn(
                  'flex flex-1 items-center justify-center gap-2 rounded-lg border px-4 py-3 text-xs font-medium transition-colors',
                  active
                    ? 'border-accent bg-accent-soft text-accent'
                    : 'border-subtle text-muted hover:border-strong hover:text-content',
                )}
              >
                <Icon className="h-4 w-4" aria-hidden />
                {option.label}
              </button>
            );
          })}
        </div>
        <p className="mt-3 text-xs text-faint">
          Your choice is stored in this browser and applied before first paint, so there is no flash
          on reload.
        </p>
      </CardBody>
    </Card>
  );
}

function PasswordCard() {
  const changePassword = useChangePassword();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');

  const mismatch = confirm.length > 0 && next !== confirm;
  const valid = current && next.length >= 12 && next === confirm;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!valid) return;
    changePassword.mutate(
      { current_password: current, new_password: next },
      {
        onSuccess: () => {
          setCurrent('');
          setNext('');
          setConfirm('');
        },
      },
    );
  };

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Change password</CardTitle>
          <p className="mt-0.5 text-xs text-muted">
            All sessions — including this one — are signed out afterwards.
          </p>
        </div>
      </CardHeader>
      <CardBody>
        <form onSubmit={submit} className="space-y-3">
          <Input
            label="Current password"
            type="password"
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
            autoComplete="current-password"
            required
          />
          <Input
            label="New password"
            type="password"
            value={next}
            onChange={(event) => setNext(event.target.value)}
            autoComplete="new-password"
            required
            hint="At least 12 characters, using three of: lowercase, uppercase, digit, symbol."
          />
          <Input
            label="Confirm new password"
            type="password"
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
            autoComplete="new-password"
            required
            {...(mismatch ? { error: 'Passwords do not match' } : {})}
          />
          <Button
            type="submit"
            variant="primary"
            size="sm"
            loading={changePassword.isPending}
            disabled={!valid}
            leftIcon={<KeyRound className="h-3.5 w-3.5" />}
          >
            Change password
          </Button>
        </form>
      </CardBody>
    </Card>
  );
}

function SessionsCard() {
  const { data: sessions, isLoading } = useSessions();
  const revoke = useRevokeSession();

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Active sessions</CardTitle>
          <p className="mt-0.5 text-xs text-muted">Each entry is one sign-in on one device.</p>
        </div>
      </CardHeader>
      <CardBody className="p-0">
        {isLoading ? (
          <div className="p-5">
            <Skeleton className="h-16" />
          </div>
        ) : !sessions?.length ? (
          <p className="px-5 py-6 text-center text-xs text-muted">No active sessions.</p>
        ) : (
          <ul className="divide-y divide-[var(--color-border-subtle)]">
            {sessions.map((session) => (
              <li key={session.id} className="flex items-center justify-between gap-3 px-5 py-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <p className="truncate text-xs font-medium">{session.ip_address ?? 'unknown IP'}</p>
                    {session.is_current && <Badge tone="accent">this device</Badge>}
                  </div>
                  <p className="mt-0.5 truncate text-[0.625rem] text-faint">
                    {session.user_agent ?? 'unknown client'}
                  </p>
                  <p className="mt-0.5 text-[0.625rem] text-faint">
                    Started {formatRelativeTime(session.created_at)} · expires{' '}
                    {formatDateTime(session.expires_at)}
                  </p>
                </div>
                {!session.is_current && (
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    aria-label="Revoke this session"
                    onClick={() => revoke.mutate(session.id)}
                  >
                    <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  );
}

function AICard() {
  const { data: ai } = useAIStatus();
  if (!ai) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="h-4 w-4" aria-hidden /> AI features
        </CardTitle>
        <Badge tone="neutral">not implemented</Badge>
      </CardHeader>
      <CardBody>
        <p className="text-xs text-muted">{ai.message}</p>
        <div className="mt-3 grid gap-1.5 sm:grid-cols-2">
          {ai.capabilities.map((capability) => (
            <div key={capability.name} className="flex items-start justify-between gap-2 text-xs">
              <div className="min-w-0">
                <p className="truncate font-medium text-content">{humanize(capability.name)}</p>
                <p className="truncate text-[0.625rem] text-faint">{capability.description}</p>
              </div>
              <Badge tone="neutral" className="shrink-0">
                {capability.planned_for ?? 'planned'}
              </Badge>
            </div>
          ))}
        </div>
      </CardBody>
    </Card>
  );
}

export default function SettingsPage() {
  const user = useAuthStore((s) => s.user);
  const { data: system } = useSystemInfo();
  const { data: updates } = useUpdateInfo();
  const { can } = usePermission();

  return (
    <div className="space-y-5">
      <PageHeader title="Settings" description="Your profile, appearance, sessions and platform information." />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Profile</CardTitle>
          </CardHeader>
          <CardBody>
            <dl className="space-y-0.5">
              <KeyValue label="Username">{user?.username ?? '—'}</KeyValue>
              <KeyValue label="Email">{user?.email ?? '—'}</KeyValue>
              <KeyValue label="Full name">{user?.full_name ?? '—'}</KeyValue>
              <KeyValue label="Role">{humanize(user?.role)}</KeyValue>
              <KeyValue label="Permissions">{user?.permissions.length ?? 0}</KeyValue>
              <KeyValue label="Last sign-in">{formatDateTime(user?.last_login_at)}</KeyValue>
            </dl>
          </CardBody>
        </Card>

        <AppearanceCard />
        <PasswordCard />
        <SessionsCard />
      </div>

      <div id="health" className="grid gap-4 lg:grid-cols-2">
        {system && (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Monitor className="h-4 w-4" aria-hidden /> Platform
              </CardTitle>
              <Badge tone="neutral">v{system.version}</Badge>
            </CardHeader>
            <CardBody>
              <dl className="space-y-0.5">
                <KeyValue label="Environment">{system.environment}</KeyValue>
                <KeyValue label="API version">{system.api_version}</KeyValue>
                <KeyValue label="Uptime">{formatDuration(system.uptime_seconds)}</KeyValue>
                <KeyValue label="Python">{system.python_version}</KeyValue>
                <KeyValue label="Host">{system.hostname ?? '—'}</KeyValue>
                <KeyValue label="Platform">{system.platform}</KeyValue>
              </dl>

              <div className="mt-4">
                <p className="mb-2 flex items-center gap-1.5 text-[0.625rem] uppercase tracking-wide text-faint">
                  <Cpu className="h-3 w-3" aria-hidden /> Feature flags
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(system.features).map(([feature, enabled]) => (
                    <Badge key={feature} tone={enabled ? 'success' : 'neutral'} dot>
                      {humanize(feature)}
                    </Badge>
                  ))}
                </div>
              </div>
            </CardBody>
          </Card>
        )}

        {updates && (
          <Card>
            <CardHeader>
              <CardTitle>Updates</CardTitle>
            </CardHeader>
            <CardBody>
              <dl className="space-y-0.5">
                <KeyValue label="Installed version">{updates.current_version}</KeyValue>
                <KeyValue label="Update check">
                  {updates.check_performed ? 'performed' : 'not performed'}
                </KeyValue>
              </dl>
              {updates.notes && <p className="mt-3 text-xs text-muted">{updates.notes}</p>}
            </CardBody>
          </Card>
        )}
      </div>

      <ProfileCard />

      <ApiKeysCard />

      {can('system:read') && <ResourceHistoryCard />}
      {can('system:manage') && <SystemSettingsCard />}

      <AICard />
    </div>
  );
}
