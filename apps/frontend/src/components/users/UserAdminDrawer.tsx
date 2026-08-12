// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Per-user administration.
 *
 * Everything an administrator can do to one account, in one place: role and
 * status, the account-recovery actions (unlock, reset password, reset MFA,
 * restore), the resource quota, and custom-role grants.
 *
 * Each destructive or security-relevant action states its consequence next to
 * the button rather than only in a confirmation, because the consequence is
 * what decides whether you press it.
 */

import { useEffect, useState } from 'react';
import { KeyRound, LockOpen, RotateCcw, ShieldOff, UserCheck } from 'lucide-react';
import type { Quota, UserDetail } from '@cyberforge/shared-types';

import {
  Badge,
  Button,
  Checkbox,
  ConfirmDialog,
  Input,
  KeyValue,
  Select,
} from '@/components/ui';
import { Collapse, Drawer } from '@/components/ui/controls';
import {
  useCustomRoles,
  useEffectivePermissions,
  useGrantRole,
  useRevokeRole,
  useSetUserQuota,
  useUserQuota,
} from '@/hooks/use-enterprise';
import {
  useResetUserMfa,
  useResetUserPassword,
  useRestoreUser,
  useUnlockUser,
  useUser,
} from '@/hooks/use-control';
import { useUpdateUser } from '@/hooks/use-platform';
import { formatRelativeTime } from '@/lib/utils';

const ROLES = ['administrator', 'instructor', 'researcher', 'student', 'guest'] as const;

function QuotaSection({ user }: { user: UserDetail }) {
  const { data: quota } = useUserQuota(user.id);
  const setQuota = useSetUserQuota(user.id);
  const [form, setForm] = useState({ max_labs: '', max_running_labs: '', max_memory_mb: '' });

  // Show the *effective* value as the placeholder so the field reads as
  // "inherited unless you type something", which is what a blank field means.
  const placeholder = (field: keyof Quota) =>
    quota ? `${quota[field]} (${quota.source[field] ?? 'global'})` : '';

  return (
    <div className="space-y-4">
      {quota && (
        <dl>
          <KeyValue label="Labs">
            {quota.used_labs} of {quota.max_labs === 0 ? 'unlimited' : quota.max_labs}
          </KeyValue>
          <KeyValue label="Running">
            {quota.used_running_labs} of{' '}
            {quota.max_running_labs === 0 ? 'unlimited' : quota.max_running_labs}
          </KeyValue>
          <KeyValue label="Memory">
            {quota.used_memory_mb} of{' '}
            {quota.max_memory_mb === 0 ? 'unlimited' : `${quota.max_memory_mb} MB`}
          </KeyValue>
        </dl>
      )}

      <p className="text-xs text-faint">
        Blank inherits from the team, then the global default. <code className="font-mono">0</code>{' '}
        means unlimited.
      </p>

      <div className="grid gap-3 sm:grid-cols-3">
        <Input
          label="Max labs"
          inputMode="numeric"
          placeholder={placeholder('max_labs')}
          value={form.max_labs}
          onChange={(event) => setForm({ ...form, max_labs: event.target.value })}
        />
        <Input
          label="Max running"
          inputMode="numeric"
          placeholder={placeholder('max_running_labs')}
          value={form.max_running_labs}
          onChange={(event) => setForm({ ...form, max_running_labs: event.target.value })}
        />
        <Input
          label="Max memory (MB)"
          inputMode="numeric"
          placeholder={placeholder('max_memory_mb')}
          value={form.max_memory_mb}
          onChange={(event) => setForm({ ...form, max_memory_mb: event.target.value })}
        />
      </div>

      <div className="flex gap-2">
        <Button
          size="sm"
          variant="primary"
          loading={setQuota.isPending}
          onClick={() =>
            setQuota.mutate({
              max_labs: form.max_labs.trim() ? Number(form.max_labs) : null,
              max_running_labs: form.max_running_labs.trim()
                ? Number(form.max_running_labs)
                : null,
              max_memory_mb: form.max_memory_mb.trim() ? Number(form.max_memory_mb) : null,
            })
          }
        >
          Apply override
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            setForm({ max_labs: '', max_running_labs: '', max_memory_mb: '' });
            setQuota.mutate({ max_labs: null, max_running_labs: null, max_memory_mb: null });
          }}
        >
          Clear overrides
        </Button>
      </div>
    </div>
  );
}

function RolesSection({ user }: { user: UserDetail }) {
  const { data: roles } = useCustomRoles();
  const { data: effective } = useEffectivePermissions(user.id);
  const grant = useGrantRole(user.id);
  const revoke = useRevokeRole(user.id);
  const [roleId, setRoleId] = useState('');
  const [reason, setReason] = useState('');
  const [expiresAt, setExpiresAt] = useState('');

  return (
    <div className="space-y-4">
      <p className="text-xs text-faint">
        Custom roles are additive — they grant on top of the built-in role and never take away.
        An expiry makes the grant just-in-time: it lapses on its own.
      </p>

      {effective && (
        <details className="rounded-lg border border-subtle px-3 py-2">
          <summary className="cursor-pointer text-xs text-muted">
            Effective permissions ({effective.length})
          </summary>
          <p className="mt-2 font-mono text-[0.625rem] leading-relaxed text-faint">
            {effective.join(', ')}
          </p>
        </details>
      )}

      {!roles?.length ? (
        <p className="text-xs text-faint">No custom roles defined yet.</p>
      ) : (
        <>
          <Select
            label="Role"
            value={roleId}
            onChange={(event) => setRoleId(event.target.value)}
          >
            <option value="">Select a role…</option>
            {roles.map((role) => (
              <option key={role.id} value={role.id}>
                {role.name} ({role.permissions.length} permissions)
              </option>
            ))}
          </Select>

          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              label="Expires"
              type="datetime-local"
              hint="Optional. Blank grants indefinitely."
              value={expiresAt}
              onChange={(event) => setExpiresAt(event.target.value)}
            />
            <Input
              label="Reason"
              hint="Recorded in the audit trail."
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="incident 4412"
            />
          </div>

          <div className="flex gap-2">
            <Button
              size="sm"
              variant="primary"
              disabled={!roleId}
              loading={grant.isPending}
              onClick={() =>
                grant.mutate({
                  role_id: roleId,
                  expires_at: expiresAt ? new Date(expiresAt).toISOString() : null,
                  reason: reason.trim() || undefined,
                })
              }
            >
              Grant
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={!roleId}
              loading={revoke.isPending}
              onClick={() => revoke.mutate(roleId)}
            >
              Revoke
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

export function UserAdminDrawer({
  userId,
  onClose,
}: {
  userId: string | null;
  onClose: () => void;
}) {
  const { data: user } = useUser(userId ?? undefined);
  const updateUser = useUpdateUser();
  const unlock = useUnlockUser();
  const resetPassword = useResetUserPassword();
  const restore = useRestoreUser();
  const resetMfa = useResetUserMfa();

  const [role, setRole] = useState('student');
  const [isActive, setIsActive] = useState(true);
  const [newPassword, setNewPassword] = useState('');
  const [confirmResetMfa, setConfirmResetMfa] = useState(false);

  // Seed from the *identity* of the user being edited, not from the query
  // result. Depending on `user` re-seeded on every refetch — and any other
  // action in this drawer (Unlock, Reset MFA, Restore, Set quota) invalidates
  // `users.all`, which refetches — so a half-typed password or an unsaved role
  // change was silently discarded mid-edit.
  useEffect(() => {
    if (!user) return;
    setRole(user.role);
    setIsActive(user.is_active);
    setNewPassword('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId]);

  if (!userId) return null;

  const dirty = Boolean(user) && (role !== user?.role || isActive !== user?.is_active);

  return (
    <Drawer
      open
      onClose={onClose}
      width="lg"
      title={user?.username ?? 'Loading…'}
      description={user?.email}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
          <Button
            variant="primary"
            disabled={!dirty}
            loading={updateUser.isPending}
            onClick={() =>
              user && updateUser.mutate({ userId: user.id, input: { role, is_active: isActive } })
            }
          >
            Save changes
          </Button>
        </>
      }
    >
      {!user ? (
        <p className="text-sm text-faint">Loading account detail…</p>
      ) : (
      <div className="space-y-5">
        <div className="flex flex-wrap gap-2">
          <Badge tone={user.is_active ? 'success' : 'neutral'} dot>
            {user.is_active ? 'active' : 'disabled'}
          </Badge>
          {user.is_locked && <Badge tone="danger">locked</Badge>}
          {user.is_superuser && <Badge tone="accent">superuser</Badge>}
          {user.deleted_at && <Badge tone="warning">deleted</Badge>}
        </div>

        <dl>
          <KeyValue label="Created">{formatRelativeTime(user.created_at)}</KeyValue>
          <KeyValue label="Last login">
            {user.last_login_at ? formatRelativeTime(user.last_login_at) : 'never'}
          </KeyValue>
          <KeyValue label="Failed logins">{user.failed_login_count ?? 0}</KeyValue>
        </dl>

        {/* -------------------------------------------------------- access */}
        <div className="grid gap-4 sm:grid-cols-2">
          <Select label="Role" value={role} onChange={(event) => setRole(event.target.value)}>
            {ROLES.map((entry) => (
              <option key={entry} value={entry}>
                {entry}
              </option>
            ))}
          </Select>
          <div className="flex items-end pb-2">
            <Checkbox
              label="Account enabled"
              hint="Disabling revokes access on the next request, not at token expiry."
              checked={isActive}
              onChange={(event) => setIsActive(event.target.checked)}
            />
          </div>
        </div>

        {/* ------------------------------------------------------ recovery */}
        <Collapse title="Account recovery" defaultOpen={user.is_locked}>
          <div className="space-y-4">
            {user.is_locked && (
              <div>
                <Button
                  size="sm"
                  leftIcon={<LockOpen className="h-3.5 w-3.5" />}
                  loading={unlock.isPending}
                  onClick={() => unlock.mutate(user.id)}
                >
                  Unlock account
                </Button>
                <p className="mt-1.5 text-xs text-faint">
                  Locked after repeated failed sign-ins. Unlocking clears the counter.
                </p>
              </div>
            )}

            <div>
              <div className="flex gap-2">
                <Input
                  aria-label="New password"
                  className="flex-1"
                  type="password"
                  placeholder="New password"
                  value={newPassword}
                  onChange={(event) => setNewPassword(event.target.value)}
                />
                <Button
                  size="sm"
                  leftIcon={<KeyRound className="h-3.5 w-3.5" />}
                  disabled={newPassword.length < 12}
                  loading={resetPassword.isPending}
                  onClick={() =>
                    resetPassword.mutate(
                      { userId: user.id, password: newPassword },
                      { onSuccess: () => setNewPassword('') },
                    )
                  }
                >
                  Reset
                </Button>
              </div>
              <p className="mt-1.5 text-xs text-faint">
                Revokes every session that account holds. At least 12 characters.
              </p>
            </div>

            <div>
              <Button
                size="sm"
                variant="danger"
                leftIcon={<ShieldOff className="h-3.5 w-3.5" />}
                loading={resetMfa.isPending}
                onClick={() => setConfirmResetMfa(true)}
              >
                Reset two-factor
              </Button>
              <p className="mt-1.5 text-xs text-faint">
                For a user who lost their authenticator <em>and</em> their recovery codes. Removes
                the second factor entirely; recorded against you in the audit trail.
              </p>
            </div>

            {user.deleted_at && (
              <div>
                <Button
                  size="sm"
                  leftIcon={<RotateCcw className="h-3.5 w-3.5" />}
                  loading={restore.isPending}
                  onClick={() => restore.mutate(user.id)}
                >
                  Restore account
                </Button>
                <p className="mt-1.5 text-xs text-faint">
                  Soft-deleted {formatRelativeTime(user.deleted_at)}. Their labs and findings were
                  never removed.
                </p>
              </div>
            )}
          </div>
        </Collapse>

        <Collapse title="Quota">
          <QuotaSection user={user} />
        </Collapse>

        <Collapse title="Custom roles">
          <RolesSection user={user} />
        </Collapse>
      </div>
      )}

      {/* Removing someone's second factor is irreversible from their side and
          recorded against the admin who did it. Every other destructive action
          in the app confirms; this one is arguably the most consequential. */}
      <ConfirmDialog
        open={confirmResetMfa}
        onClose={() => setConfirmResetMfa(false)}
        onConfirm={() => {
          if (user) resetMfa.mutate(user.id, { onSuccess: () => setConfirmResetMfa(false) });
        }}
        title="Reset two-factor authentication?"
        description={`This removes the second factor from ${user?.username ?? 'this account'} entirely. They will be able to sign in with their password alone until they enrol again. The action is recorded against you.`}
        confirmLabel="Reset two-factor"
        destructive
        loading={resetMfa.isPending}
      />
    </Drawer>
  );
}

export const USER_ADMIN_ICON = UserCheck;
