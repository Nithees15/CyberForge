// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { type FormEvent, useState } from 'react';
import { Lock, Plus, Shield, Trash2, Users as UsersIcon } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Input,
  Modal,
  Select,
  Skeleton,
  Stat,
} from '@/components/ui';
import { TruncationNotice } from '@/components/ui/controls';
import { UserAdminDrawer } from '@/components/users/UserAdminDrawer';
import { usePermission, usePermissionMatrix } from '@/hooks/use-auth';
import { useCreateUser, useDeleteUser, useUpdateUser, useUserStats, useUsers } from '@/hooks/use-platform';
import { formatRelativeTime, humanize } from '@/lib/utils';

const ROLES = ['administrator', 'instructor', 'researcher', 'student', 'guest'] as const;

const ROLE_TONE = {
  administrator: 'danger',
  instructor: 'warning',
  researcher: 'accent',
  student: 'info',
  guest: 'neutral',
} as const;

function CreateUserModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const createUser = useCreateUser();
  const [form, setForm] = useState({
    username: '',
    email: '',
    full_name: '',
    password: '',
    role: 'student' as (typeof ROLES)[number],
  });

  const set = (key: keyof typeof form) => (event: { target: { value: string } }) =>
    setForm((current) => ({ ...current, [key]: event.target.value }));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    createUser.mutate(
      {
        username: form.username.trim(),
        email: form.email.trim(),
        full_name: form.full_name.trim() || null,
        password: form.password,
        role: form.role,
      },
      {
        onSuccess: () => {
          setForm({ username: '', email: '', full_name: '', password: '', role: 'student' });
          onClose();
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Create a user"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={submit}
            loading={createUser.isPending}
            disabled={!form.username || !form.email || form.password.length < 12}
          >
            Create user
          </Button>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Input label="Username" value={form.username} onChange={set('username')} required autoFocus />
          <Input label="Email" type="email" value={form.email} onChange={set('email')} required />
        </div>
        <Input label="Full name" value={form.full_name} onChange={set('full_name')} />
        <Input
          label="Password"
          type="password"
          value={form.password}
          onChange={set('password')}
          required
          hint="At least 12 characters, using three of: lowercase, uppercase, digit, symbol."
        />
        <Select label="Role" value={form.role} onChange={set('role')}>
          {ROLES.map((role) => (
            <option key={role} value={role}>
              {humanize(role)}
            </option>
          ))}
        </Select>
      </form>
    </Modal>
  );
}

export default function UsersPage() {
  const { can, isAdmin } = usePermission();
  const [createOpen, setCreateOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [roleFilter, setRoleFilter] = useState('');
  const [managing, setManaging] = useState<string | null>(null);

  const { data, isLoading, isError, refetch } = useUsers({
    page_size: 50,
    ...(roleFilter ? { role: roleFilter } : {}),
  });
  const { data: stats } = useUserStats();
  const { data: matrix } = usePermissionMatrix();

  const updateUser = useUpdateUser();
  const deleteUser = useDeleteUser();

  return (
    <div className="space-y-5">
      <PageHeader
        title="Users"
        description="Accounts, roles and effective permissions."
        actions={
          can('user:write') && (
            <Button
              variant="primary"
              size="sm"
              leftIcon={<Plus className="h-4 w-4" />}
              onClick={() => setCreateOpen(true)}
            >
              New user
            </Button>
          )
        }
      />

      {stats && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Total" value={stats.total} icon={<UsersIcon className="h-4 w-4" />} />
          <Stat label="Active" value={stats.active} tone="success" />
          <Stat label="Locked" value={stats.locked} tone={stats.locked ? 'warning' : 'neutral'} />
          <Stat label="New (30d)" value={stats.created_last_30_days} />
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={() => setRoleFilter('')}>
          <Badge tone={roleFilter === '' ? 'accent' : 'neutral'}>All roles</Badge>
        </button>
        {ROLES.map((role) => (
          <button key={role} type="button" onClick={() => setRoleFilter(role)}>
            <Badge tone={roleFilter === role ? 'accent' : 'neutral'}>
              {humanize(role)}
              {stats && ` · ${stats.by_role[role] ?? 0}`}
            </Badge>
          </button>
        ))}
      </div>

      {isLoading ? (
        <Skeleton className="h-64" />
      ) : isError ? (
        <ErrorState title="Could not load users" onRetry={() => void refetch()} />
      ) : !data?.items.length ? (
        <Card>
          <EmptyState icon={<UsersIcon className="h-6 w-6" />} title="No users match this filter" />
        </Card>
      ) : (
        <Card>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-subtle text-[0.625rem] uppercase tracking-wide text-faint">
                <tr>
                  <th className="px-4 py-2.5 font-medium">User</th>
                  <th className="px-4 py-2.5 font-medium">Role</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">Last seen</th>
                  <th className="px-4 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {data.items.map((user) => (
                  <tr key={user.id} className="transition-colors hover:bg-surface-hover">
                    <td className="px-4 py-2.5">
                      <p className="font-medium">{user.full_name || user.username}</p>
                      <p className="text-[0.625rem] text-faint">
                        {user.username} · {user.email}
                      </p>
                    </td>
                    <td className="px-4 py-2.5">
                      {isAdmin ? (
                        <select
                          value={user.role}
                          onChange={(event) =>
                            updateUser.mutate({ userId: user.id, input: { role: event.target.value } })
                          }
                          aria-label={`Role for ${user.username}`}
                          className="h-7 rounded-md border border-subtle bg-surface-raised px-2 text-[0.6875rem] capitalize"
                        >
                          {ROLES.map((role) => (
                            <option key={role} value={role}>
                              {humanize(role)}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <Badge tone={ROLE_TONE[user.role as keyof typeof ROLE_TONE] ?? 'neutral'}>
                          {humanize(user.role)}
                        </Badge>
                      )}
                    </td>
                    <td className="px-4 py-2.5">
                      <div className="flex flex-wrap gap-1">
                        <Badge tone={user.is_active ? 'success' : 'neutral'} dot>
                          {user.is_active ? 'active' : 'disabled'}
                        </Badge>
                        {user.is_superuser && (
                          <Badge tone="danger">
                            <Shield className="h-3 w-3" aria-hidden /> superuser
                          </Badge>
                        )}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-faint">
                      {formatRelativeTime(user.last_seen_at ?? user.last_login_at)}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      {can('user:write') && (
                        <Button size="sm" variant="ghost" onClick={() => setManaging(user.id)}>
                          Manage
                        </Button>
                      )}
                      {can('user:delete') && (
                        <Button
                          size="icon-sm"
                          variant="ghost"
                          aria-label={`Delete ${user.username}`}
                          onClick={() => setConfirmDelete(user.id)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <TruncationNotice shown={data.items.length} total={data.meta.total} noun="users" />
        </Card>
      )}

      {/* The role matrix, published by the server, so nobody has to guess what
          a role actually grants. */}
      {matrix && (
        <Card>
          <CardBody>
            <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold">
              <Lock className="h-4 w-4" aria-hidden /> Role permissions
            </h3>
            <div className="space-y-3">
              {ROLES.map((role) => (
                <div key={role}>
                  <div className="mb-1 flex items-center gap-2">
                    <Badge tone={ROLE_TONE[role]}>{humanize(role)}</Badge>
                    <span className="text-[0.625rem] text-faint">
                      {matrix.roles[role]?.length ?? 0} permissions
                    </span>
                  </div>
                  <p className="text-xs text-muted">{matrix.descriptions[role]}</p>
                </div>
              ))}
            </div>
          </CardBody>
        </Card>
      )}

      <CreateUserModal open={createOpen} onClose={() => setCreateOpen(false)} />

      <UserAdminDrawer userId={managing} onClose={() => setManaging(null)} />

      <ConfirmDialog
        open={confirmDelete !== null}
        onClose={() => setConfirmDelete(null)}
        onConfirm={() => {
          if (confirmDelete) deleteUser.mutate(confirmDelete);
          setConfirmDelete(null);
        }}
        title="Delete this user?"
        description="The account is soft-deleted and all its sessions are revoked. The last administrator cannot be removed."
        confirmLabel="Delete user"
        destructive
        loading={deleteUser.isPending}
      />
    </div>
  );
}
