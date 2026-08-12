// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useState } from 'react';
import { KeyRound, ShieldCheck, ShieldX, Users, Webhook as WebhookIcon } from 'lucide-react';

import { IdentityProviderForm } from '@/components/settings/IdentityProviderForm';
import { useUpdateCustomRole, useUpdateTeam } from '@/hooks/use-control';
import { ListEditor } from '@/components/ui/controls';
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
  Input,
  KeyValue,
  Modal,
  Skeleton,
  Stat,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import {
  useAuditChainVerification,
  useBeginMfaEnrolment,
  useConfirmMfaEnrolment,
  useCreateCustomRole,
  useCreateTeam,
  useCreateWebhook,
  useAddTeamMember,
  useCustomRoles,
  useDeleteCustomRole,
  useDeleteTeam,
  useDeleteWebhook,
  useDisableMfa,
  useIdentityProviders,
  useMfaStatus,
  useMyQuota,
  useRegenerateRecoveryCodes,
  useSessionPolicy,
  useRemoveTeamMember,
  useTeamMembers,
  useTeams,
  useTestIdentityProvider,
  useTestWebhook,
  useUpdateWebhook,
  useWebhookDeliveries,
  useWebhookEvents,
  useWebhooks,
} from '@/hooks/use-enterprise';
import { formatDuration, formatRelativeTime } from '@/lib/utils';

// -------------------------------------------------------------------- MFA

/**
 * TOTP enrolment.
 *
 * The secret and the recovery codes are shown once and never again, so the
 * flow deliberately keeps them on screen until the user confirms a code —
 * closing early loses them, and the copy says so.
 */
function MfaCard() {
  const { data: status, isLoading } = useMfaStatus();
  const begin = useBeginMfaEnrolment();
  const confirm = useConfirmMfaEnrolment();
  const regenerate = useRegenerateRecoveryCodes();
  const disable = useDisableMfa();

  const [code, setCode] = useState('');
  const [disabling, setDisabling] = useState(false);
  const [disableCode, setDisableCode] = useState('');

  if (isLoading) return <Skeleton className="h-48 w-full" />;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Two-factor authentication</CardTitle>
        {status?.enabled ? (
          <Badge tone="success" dot>
            enabled
          </Badge>
        ) : status?.required ? (
          <Badge tone="warning" dot>
            required
          </Badge>
        ) : (
          <Badge tone="neutral">not enrolled</Badge>
        )}
      </CardHeader>

      <CardBody className="space-y-4">
        {status?.enabled && (
          <>
            <dl>
              <KeyValue label="Device">{status.label ?? '—'}</KeyValue>
              <KeyValue label="Last used">
                {status.last_used_at ? formatRelativeTime(status.last_used_at) : 'never'}
              </KeyValue>
              <KeyValue label="Recovery codes left">{status.recovery_codes_remaining}</KeyValue>
            </dl>

            {status.recovery_codes_remaining <= 2 && (
              <p className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
                Only {status.recovery_codes_remaining} recovery codes remain. Regenerate now — if
                you lose your authenticator with none left, an administrator has to reset MFA for
                you.
              </p>
            )}

            <div className="flex flex-wrap gap-2">
              <Button
                onClick={() => {
                  const entered = window.prompt('Enter a current code to regenerate:');
                  if (entered) regenerate.mutate(entered);
                }}
                loading={regenerate.isPending}
              >
                Regenerate recovery codes
              </Button>
              <Button variant="danger" leftIcon={<ShieldX className="h-4 w-4" />} onClick={() => setDisabling(true)}>
                Disable
              </Button>
            </div>

            {regenerate.data && (
              <RecoveryCodeList codes={regenerate.data} />
            )}
          </>
        )}

        {!status?.enabled && !begin.data && (
          <>
            <p className="text-sm text-muted">
              A password alone protects an account that can reach the Docker socket. Adding a
              second factor is the single highest-value change you can make here.
            </p>
            <Button
              variant="primary"
              leftIcon={<KeyRound className="h-4 w-4" />}
              loading={begin.isPending}
              onClick={() => begin.mutate(undefined)}
            >
              Set up an authenticator
            </Button>
          </>
        )}

        {begin.data && !status?.enabled && (
          <div className="space-y-4">
            <div className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
              These values are shown <strong>once</strong>. Store them before you finish.
            </div>

            <div>
              <p className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
                Secret (type this into your authenticator)
              </p>
              <code className="block break-all rounded-lg bg-surface-hover px-3 py-2 font-mono text-sm">
                {begin.data.secret}
              </code>
            </div>

            <div>
              <p className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
                Provisioning URI
              </p>
              <code className="block break-all rounded-lg bg-surface-hover px-3 py-2 font-mono text-[0.7rem] text-muted">
                {begin.data.provisioning_uri}
              </code>
            </div>

            <RecoveryCodeList codes={begin.data.recovery_codes} />

            <form
              className="flex items-end gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                confirm.mutate(code, { onSuccess: () => setCode('') });
              }}
            >
              <Input
                label="Enter a code from your authenticator"
                className="flex-1"
                inputMode="numeric"
                autoComplete="one-time-code"
                value={code}
                onChange={(event) => setCode(event.target.value)}
              />
              <Button type="submit" variant="primary" loading={confirm.isPending}>
                Confirm
              </Button>
            </form>
          </div>
        )}
      </CardBody>

      <Modal
        open={disabling}
        onClose={() => setDisabling(false)}
        title="Disable two-factor authentication"
        description="This weakens your account and is recorded in the audit trail."
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setDisabling(false)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              loading={disable.isPending}
              disabled={!disableCode}
              onClick={() =>
                disable.mutate(disableCode, {
                  onSuccess: () => {
                    setDisabling(false);
                    setDisableCode('');
                  },
                })
              }
            >
              Disable
            </Button>
          </>
        }
      >
        <Input
          label="Current code"
          value={disableCode}
          onChange={(event) => setDisableCode(event.target.value)}
        />
      </Modal>
    </Card>
  );
}

function RecoveryCodeList({ codes }: { codes: string[] }) {
  return (
    <div>
      <p className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
        Recovery codes — each works once
      </p>
      <ul className="grid grid-cols-2 gap-1 rounded-lg bg-surface-hover p-3 font-mono text-xs sm:grid-cols-3">
        {codes.map((recoveryCode) => (
          <li key={recoveryCode}>{recoveryCode}</li>
        ))}
      </ul>
    </div>
  );
}

// ------------------------------------------------------------------ quota

function QuotaCard() {
  const { data: quota, isLoading } = useMyQuota();
  if (isLoading) return <Skeleton className="h-32 w-full" />;
  if (!quota) return null;

  const describe = (limit: number, used: number, field: string) =>
    limit === 0 ? `${used} used (unlimited)` : `${used} of ${limit} (${quota.source[field]})`;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Your quota</CardTitle>
      </CardHeader>
      <CardBody>
        <dl>
          <KeyValue label="Labs">{describe(quota.max_labs, quota.used_labs, 'max_labs')}</KeyValue>
          <KeyValue label="Running labs">
            {describe(quota.max_running_labs, quota.used_running_labs, 'max_running_labs')}
          </KeyValue>
          <KeyValue label="Memory">
            {describe(quota.max_memory_mb, quota.used_memory_mb, 'max_memory_mb')} MB
          </KeyValue>
          <KeyValue label="Storage">
            {describe(quota.max_storage_mb, quota.used_storage_mb, 'max_storage_mb')} MB
          </KeyValue>
        </dl>
      </CardBody>
    </Card>
  );
}

// ------------------------------------------------------------------ audit

function AuditIntegrityCard() {
  const [enabled, setEnabled] = useState(false);
  const { data, isFetching } = useAuditChainVerification({ enabled });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Audit integrity</CardTitle>
        {data && (
          <Badge tone={data.valid ? 'success' : 'danger'} dot>
            {data.valid ? 'intact' : 'broken'}
          </Badge>
        )}
      </CardHeader>
      <CardBody className="space-y-3">
        <p className="text-sm text-muted">
          Every audit entry is hashed together with its predecessor. Recomputing the chain detects
          an entry that was modified or removed after it was written.
        </p>
        <p className="text-xs text-faint">
          This detects tampering; it does not prevent it. Anyone with write access to the database
          can rewrite the whole chain — export entries off-host if you need that guarantee.
        </p>

        {data && (
          <>
            <dl>
              <KeyValue label="Entries checked">{data.checked}</KeyValue>
              <KeyValue label="Head sequence">{data.head_sequence ?? 0}</KeyValue>
              {data.broken_at_sequence !== null && (
                <KeyValue label="Broken at">sequence {data.broken_at_sequence}</KeyValue>
              )}
            </dl>
            <p className={`text-xs ${data.valid ? 'text-muted' : 'text-danger'}`}>{data.detail}</p>
          </>
        )}

        <Button
          loading={isFetching}
          leftIcon={<ShieldCheck className="h-4 w-4" />}
          onClick={() => setEnabled(true)}
        >
          Verify the chain
        </Button>
      </CardBody>
    </Card>
  );
}

// --------------------------------------------------------------- webhooks

function DeliveriesPanel({ webhookId }: { webhookId: string }) {
  const { data: deliveries } = useWebhookDeliveries(webhookId);

  if (!deliveries?.length) {
    return <p className="mt-2 border-t border-subtle pt-2 text-xs text-faint">No deliveries yet.</p>;
  }

  return (
    <ul className="mt-2 space-y-1 border-t border-subtle pt-2">
      {deliveries.slice(0, 10).map((delivery) => (
        <li key={delivery.id} className="flex items-center gap-2 text-xs">
          <Badge tone={delivery.succeeded ? 'success' : 'danger'}>
            {delivery.status_code ?? 'error'}
          </Badge>
          <span className="font-mono">{delivery.event}</span>
          <span className="text-faint">attempt {delivery.attempt}</span>
          <span className="ml-auto text-faint">{formatRelativeTime(delivery.created_at)}</span>
          {delivery.error && <p className="w-full truncate text-danger">{delivery.error}</p>}
        </li>
      ))}
    </ul>
  );
}

function WebhooksCard() {
  const { data: webhooks, isLoading } = useWebhooks();
  const create = useCreateWebhook();
  const test = useTestWebhook();
  const update = useUpdateWebhook();
  const remove = useDeleteWebhook();
  const { data: catalogue } = useWebhookEvents();

  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ name: '', url: '' });
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [showDeliveries, setShowDeliveries] = useState<string | null>(null);

  if (isLoading) return <Skeleton className="h-48 w-full" />;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Webhooks</CardTitle>
        <Button
          size="sm"
          onClick={() => {
            // Clear the previous result before opening. `create.data` holds the
            // one-time signing secret, and without this reset "Add a webhook"
            // reopened showing the *previous* webhook's secret above a blank
            // form — a credential displayed out of context, and attributable to
            // the wrong webhook. `ApiKeysCard` already does this; it was simply
            // not done here.
            create.reset();
            setForm({ name: '', url: '' });
            setCreating(true);
          }}
        >
          Add
        </Button>
      </CardHeader>

      <CardBody className="space-y-3">
        {webhooks?.length === 0 && (
          <EmptyState
            icon={<WebhookIcon className="h-6 w-6" />}
            title="No webhooks"
            description="Deliver platform events to a SIEM, a chat channel or your own automation. Every delivery is HMAC-signed."
          />
        )}

        {webhooks?.map((hook) => (
          <div
            key={hook.id}
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-subtle px-3 py-2"
          >
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="font-medium">{hook.name}</span>
                <Badge tone={hook.enabled ? 'success' : 'neutral'}>
                  {hook.enabled ? 'enabled' : 'disabled'}
                </Badge>
                {hook.consecutive_failures > 0 && (
                  <Badge tone="danger">{hook.consecutive_failures} failures</Badge>
                )}
              </div>
              <p className="truncate font-mono text-xs text-faint">{hook.url}</p>
              {hook.disabled_reason && (
                <p className="text-xs text-danger">{hook.disabled_reason}</p>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" loading={test.isPending} onClick={() => test.mutate(hook.id)}>
                Test
              </Button>
              <Button
                size="sm"
                variant="ghost"
                loading={update.isPending}
                onClick={() => update.mutate({ id: hook.id, enabled: !hook.enabled })}
              >
                {hook.enabled ? 'Disable' : 'Enable'}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setShowDeliveries(showDeliveries === hook.id ? null : hook.id)}
              >
                Deliveries
              </Button>
              <Button size="sm" variant="danger" onClick={() => setConfirmDelete(hook.id)}>
                Delete
              </Button>
            </div>
            {showDeliveries === hook.id && <DeliveriesPanel webhookId={hook.id} />}
          </div>
        ))}

        {catalogue && (
          <p className="text-xs text-faint">
            {catalogue.length} subscribable events. Use <code className="font-mono">*</code> to
            receive everything.
          </p>
        )}
      </CardBody>

      <Modal
        open={creating}
        onClose={() => setCreating(false)}
        title="Add a webhook"
        description="The signing secret is returned once, when the webhook is created."
        footer={
          <>
            <Button variant="ghost" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={create.isPending}
              disabled={!form.name.trim() || !form.url.trim()}
              onClick={() =>
                create.mutate(
                  { name: form.name.trim(), url: form.url.trim(), events: ['*'] },
                  { onSuccess: () => setForm({ name: '', url: '' }) },
                )
              }
            >
              Create
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Input
            label="Name"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
          <Input
            label="URL"
            hint="Must be http:// or https://"
            value={form.url}
            onChange={(event) => setForm({ ...form, url: event.target.value })}
            placeholder="https://siem.internal/hooks/cyberforge"
          />

          {create.data && (
            <div className="space-y-1 rounded-lg border border-warning/30 bg-warning-soft p-3">
              <p className="text-xs font-medium text-warning">
                Signing secret — shown once. Store it in your receiver now.
              </p>
              <code className="block break-all font-mono text-xs">{create.data.secret}</code>
            </div>
          )}
        </div>
      </Modal>

      <ConfirmDialog
        open={confirmDelete !== null}
        onClose={() => setConfirmDelete(null)}
        onConfirm={() => {
          if (confirmDelete) remove.mutate(confirmDelete);
          setConfirmDelete(null);
        }}
        title="Delete this webhook?"
        description="Deliveries stop immediately. The delivery history is retained."
        confirmLabel="Delete"
        destructive
      />
    </Card>
  );
}

// ------------------------------------------------------------------ teams

function TeamMembersPanel({ teamId, maxLabs }: { teamId: string; maxLabs: number | null }) {
  const { data: members } = useTeamMembers(teamId);
  const updateTeam = useUpdateTeam();
  const [limit, setLimit] = useState(maxLabs === null ? '' : String(maxLabs));
  const add = useAddTeamMember(teamId);
  const remove = useRemoveTeamMember(teamId);
  const [userId, setUserId] = useState('');

  return (
    <div className="mt-2 space-y-2 border-t border-subtle pt-2">
      {members?.length === 0 && <p className="text-xs text-faint">No members yet.</p>}
      {members?.map((member) => (
        <div key={member.user_id} className="flex items-center justify-between gap-2 text-xs">
          <span>
            {member.username ?? member.user_id}
            {member.team_role === 'owner' && <Badge tone="accent">owner</Badge>}
          </span>
          <button
            type="button"
            aria-label={`Remove ${member.username ?? member.user_id}`}
            onClick={() => remove.mutate(member.user_id)}
            className="rounded p-1 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
          >
            &times;
          </button>
        </div>
      ))}

      <div className="flex gap-2">
        <Input
          aria-label="Team lab limit"
          className="flex-1"
          inputMode="numeric"
          placeholder="Labs per member (blank inherits)"
          value={limit}
          onChange={(event) => setLimit(event.target.value)}
        />
        <Button
          size="sm"
          loading={updateTeam.isPending}
          onClick={() =>
            updateTeam.mutate({
              teamId,
              input: { max_labs: limit.trim() ? Number(limit) : null },
            })
          }
        >
          Set quota
        </Button>
      </div>

      <form
        className="flex gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!userId.trim()) return;
          add.mutate({ user_id: userId.trim() }, { onSuccess: () => setUserId('') });
        }}
      >
        <Input
          aria-label="User id to add"
          className="flex-1 font-mono text-xs"
          placeholder="user id"
          value={userId}
          onChange={(event) => setUserId(event.target.value)}
        />
        <Button type="submit" size="sm" loading={add.isPending}>
          Add
        </Button>
      </form>
    </div>
  );
}

function TeamsCard() {
  const { data: teams, isLoading } = useTeams();
  const create = useCreateTeam();
  const remove = useDeleteTeam();
  const { can } = usePermission();
  const canManage = can('team:manage');

  const [name, setName] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  if (isLoading) return <Skeleton className="h-40 w-full" />;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Teams</CardTitle>
      </CardHeader>
      <CardBody className="space-y-3">
        {teams?.length === 0 && (
          <EmptyState
            icon={<Users className="h-6 w-6" />}
            title="No teams"
            description="A team quota applies to each member individually, not as a shared pool — a pool would let one member starve the rest."
          />
        )}

        {teams?.map((team) => (
          <div key={team.id} className="rounded-lg border border-subtle px-3 py-2">
            <div className="flex items-center justify-between gap-2">
              <div>
                <span className="font-medium">{team.name}</span>
                <p className="text-xs text-faint">
                  {team.member_count} member{team.member_count === 1 ? '' : 's'}
                  {team.max_labs !== null && ` · ${team.max_labs} labs each`}
                </p>
              </div>
              <div className="flex gap-2">
                {canManage && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => setExpanded(expanded === team.id ? null : team.id)}
                  >
                    {expanded === team.id ? 'Hide' : 'Members'}
                  </Button>
                )}
                {canManage && (
                  <Button size="sm" variant="danger" onClick={() => setConfirmDelete(team.id)}>
                    Delete
                  </Button>
                )}
              </div>
            </div>
            {expanded === team.id && <TeamMembersPanel teamId={team.id} maxLabs={team.max_labs} />}
          </div>
        ))}

        {canManage && (
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              if (!name.trim()) return;
              create.mutate({ name: name.trim() }, { onSuccess: () => setName('') });
            }}
          >
            <Input
              aria-label="New team name"
              className="flex-1"
              placeholder="Team name"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
            <Button type="submit" loading={create.isPending}>
              Create
            </Button>
          </form>
        )}
      </CardBody>

      <ConfirmDialog
        open={confirmDelete !== null}
        onClose={() => setConfirmDelete(null)}
        onConfirm={() => {
          if (confirmDelete) remove.mutate(confirmDelete);
          setConfirmDelete(null);
        }}
        title="Delete this team?"
        description="Members revert to the global quota. Their labs are untouched."
        confirmLabel="Delete team"
        destructive
      />
    </Card>
  );
}

// -------------------------------------------------------------- custom roles

function CustomRolesCard() {
  const { data: roles, isLoading } = useCustomRoles();
  const create = useCreateCustomRole();
  const update = useUpdateCustomRole();
  const remove = useDeleteCustomRole();

  const [editing, setEditing] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [permissions, setPermissions] = useState<string[]>([]);

  if (isLoading) return <Skeleton className="h-40 w-full" />;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Custom roles</CardTitle>
      </CardHeader>
      <CardBody className="space-y-3">
        <p className="text-xs text-faint">
          Additive only — a custom role grants on top of the built-in role and can never take
          permissions away. An unknown permission name is rejected here rather than silently
          granting nothing.
        </p>

        {roles?.length === 0 && <p className="text-sm text-faint">No custom roles yet.</p>}

        {roles?.map((role) => (
          <div key={role.id} className="rounded-lg border border-subtle px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{role.name}</span>
              <Badge tone="neutral">{role.permissions.length} permissions</Badge>
              {role.is_system && <Badge tone="accent">system</Badge>}
              {!role.is_system && (
                <div className="ml-auto flex gap-2">
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setEditing(role.id === editing ? null : role.id);
                      setPermissions([...role.permissions]);
                    }}
                  >
                    {role.id === editing ? 'Done' : 'Edit'}
                  </Button>
                  <Button size="sm" variant="danger" onClick={() => remove.mutate(role.id)}>
                    Delete
                  </Button>
                </div>
              )}
            </div>

            {role.id === editing && (
              <div className="mt-3 space-y-3">
                <ListEditor
                  label="Permissions"
                  hint="resource:action, e.g. lab:create"
                  value={permissions}
                  onChange={setPermissions}
                  placeholder="lab:create"
                />
                <Button
                  size="sm"
                  variant="primary"
                  loading={update.isPending}
                  onClick={() =>
                    update.mutate({ roleId: role.id, input: { permissions } })
                  }
                >
                  Save permissions
                </Button>
              </div>
            )}
          </div>
        ))}

        <form
          className="flex gap-2 pt-1"
          onSubmit={(event) => {
            event.preventDefault();
            if (!name.trim()) return;
            create.mutate(
              { name: name.trim(), permissions: [] },
              { onSuccess: () => setName('') },
            );
          }}
        >
          <Input
            aria-label="New role name"
            className="flex-1"
            placeholder="Role name"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <Button type="submit" loading={create.isPending}>
            Create
          </Button>
        </form>
      </CardBody>
    </Card>
  );
}

// -------------------------------------------------------------------- SSO

function SSOCard() {
  const { data: providers, isLoading } = useIdentityProviders();
  const test = useTestIdentityProvider();
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  if (isLoading) return <Skeleton className="h-32 w-full" />;

  const current = providers?.find((entry) => entry.id === editing) ?? null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Single sign-on</CardTitle>
        <Button size="sm" onClick={() => setAdding(true)}>
          Add provider
        </Button>
      </CardHeader>
      <CardBody className="space-y-3">
        {providers?.length === 0 && (
          <p className="text-sm text-muted">
            No identity providers configured. Client secrets are encrypted at rest and never
            returned by any endpoint.
          </p>
        )}

        {providers?.map((provider) => (
          <div
            key={provider.id}
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-subtle px-3 py-2"
          >
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="font-medium">{provider.name}</span>
                <Badge tone={provider.enabled ? 'success' : 'neutral'}>
                  {provider.enabled ? 'enabled' : 'disabled'}
                </Badge>
              </div>
              <p className="truncate font-mono text-xs text-faint">{provider.issuer}</p>
            </div>
            <div className="flex shrink-0 gap-2">
              <Button size="sm" loading={test.isPending} onClick={() => test.mutate(provider.id)}>
                Test discovery
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setEditing(provider.id)}>
                Edit
              </Button>
            </div>
          </div>
        ))}
      </CardBody>

      <IdentityProviderForm
        open={adding || editing !== null}
        provider={current}
        onClose={() => {
          setAdding(false);
          setEditing(null);
        }}
      />
    </Card>
  );
}

// ------------------------------------------------------------------- page

export default function SecurityPage() {
  const { data: policy } = useSessionPolicy();
  const { can } = usePermission();
  const canReadAudit = can('audit:read');
  const canManageWebhooks = can('webhook:read');
  const canManageIdp = can('idp:manage');

  return (
    <>
      <PageHeader
        title="Security"
        description="Your second factor and quota, plus platform-wide authentication policy and integrity checks."
      />

      {policy && (
        <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Stat
            label="MFA policy"
            value={
              policy.mfa_required_globally
                ? 'everyone'
                : policy.mfa_enforce_for_admins
                  ? 'administrators'
                  : 'optional'
            }
            tone={policy.mfa_required_globally ? 'success' : 'neutral'}
          />
          <Stat label="SSO" value={policy.sso_enabled ? 'enabled' : 'disabled'} />
          <Stat
            label="Idle timeout"
            value={
              policy.idle_timeout_seconds
                ? formatDuration(policy.idle_timeout_seconds)
                : 'none'
            }
          />
          <Stat
            label="Concurrent sessions"
            value={policy.max_concurrent_sessions || 'unlimited'}
          />
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <MfaCard />
        <QuotaCard />
        <TeamsCard />
        {can('role:manage') && <CustomRolesCard />}
        {canReadAudit && <AuditIntegrityCard />}
        {canManageWebhooks && <WebhooksCard />}
        {canManageIdp && <SSOCard />}
      </div>
    </>
  );
}
