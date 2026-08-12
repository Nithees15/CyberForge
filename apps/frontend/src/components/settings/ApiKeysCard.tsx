// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Self-service API keys.
 *
 * The plaintext key exists in exactly one response and is never retrievable
 * again, so the created key stays on screen until dismissed and says so
 * plainly. A key that scrolls away unnoticed is a key the user has to revoke
 * and recreate.
 */

import { useState } from 'react';
import { KeyRound, Plus, Trash2 } from 'lucide-react';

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
  Modal,
  Select,
  Skeleton,
} from '@/components/ui';
import { useApiKeys, useCreateApiKey, useRevokeApiKey } from '@/hooks/use-control';
import { formatRelativeTime } from '@/lib/utils';

const EXPIRY_OPTIONS = [
  { value: '30', label: '30 days' },
  { value: '90', label: '90 days' },
  { value: '365', label: '1 year' },
  { value: '', label: 'Never' },
];

export function ApiKeysCard() {
  const { data: keys, isLoading } = useApiKeys();
  const create = useCreateApiKey();
  const revoke = useRevokeApiKey();

  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [expiry, setExpiry] = useState('90');
  const [confirmRevoke, setConfirmRevoke] = useState<{ id: string; name: string } | null>(null);

  const close = () => {
    setCreating(false);
    setName('');
    create.reset();
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="h-4 w-4" aria-hidden /> API keys
        </CardTitle>
        <Button
          size="sm"
          leftIcon={<Plus className="h-3.5 w-3.5" />}
          onClick={() => setCreating(true)}
        >
          New key
        </Button>
      </CardHeader>

      <CardBody className="p-0">
        {isLoading ? (
          <div className="p-5">
            <Skeleton className="h-20" />
          </div>
        ) : !keys?.length ? (
          <EmptyState
            icon={<KeyRound className="h-6 w-6" />}
            title="No API keys"
            description="Use a key for scripts and CI, where signing in interactively is not possible."
          />
        ) : (
          <ul className="divide-y divide-[var(--color-border-subtle)]">
            {keys.map((key) => {
              const expired = key.expires_at ? new Date(key.expires_at) < new Date() : false;
              return (
                <li key={key.id} className="flex items-center justify-between gap-3 px-5 py-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium">{key.name}</span>
                      {key.revoked_at && <Badge tone="neutral">revoked</Badge>}
                      {expired && !key.revoked_at && <Badge tone="warning">expired</Badge>}
                    </div>
                    <p className="mt-0.5 font-mono text-[0.625rem] text-faint">
                      {key.prefix}… ·{' '}
                      {key.last_used_at
                        ? `last used ${formatRelativeTime(key.last_used_at)}`
                        : 'never used'}
                      {key.expires_at && ` · expires ${formatRelativeTime(key.expires_at)}`}
                    </p>
                  </div>
                  {!key.revoked_at && (
                    <button
                      type="button"
                      aria-label={`Revoke ${key.name}`}
                      onClick={() => setConfirmRevoke({ id: key.id, name: key.name })}
                      className="shrink-0 rounded p-1.5 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </CardBody>

      <Modal
        open={creating}
        onClose={close}
        title={create.data ? 'Key created' : 'Create an API key'}
        description={
          create.data
            ? undefined
            : 'The key carries your permissions. Treat it like a password.'
        }
        size="md"
        footer={
          create.data ? (
            <Button variant="primary" onClick={close}>
              I have stored it
            </Button>
          ) : (
            <>
              <Button variant="ghost" onClick={close}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={!name.trim()}
                loading={create.isPending}
                onClick={() =>
                  create.mutate({
                    name: name.trim(),
                    expires_in_days: expiry ? Number(expiry) : null,
                  })
                }
              >
                Create key
              </Button>
            </>
          )
        }
      >
        {create.data ? (
          <div className="space-y-3">
            <div className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
              This is the only time the key is shown. Copy it now — it cannot be retrieved again,
              only revoked and replaced.
            </div>
            <textarea
              readOnly
              rows={2}
              aria-label="API key"
              className="w-full rounded-lg border border-subtle bg-surface-hover p-3 font-mono text-xs"
              value={create.data.key}
              onFocus={(event) => event.currentTarget.select()}
            />
            <p className="text-xs text-faint">
              Send it as <code className="font-mono">Authorization: Bearer &lt;key&gt;</code>.
            </p>
          </div>
        ) : (
          <div className="space-y-4">
            <Input
              label="Name"
              hint="What this key is for — it is how you will recognise it later."
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="CI pipeline"
            />
            <Select
              label="Expires after"
              hint="A key that never expires is a key you will forget you issued."
              value={expiry}
              onChange={(event) => setExpiry(event.target.value)}
            >
              {EXPIRY_OPTIONS.map((option) => (
                <option key={option.label} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </div>
        )}
      </Modal>

      <ConfirmDialog
        open={confirmRevoke !== null}
        onClose={() => setConfirmRevoke(null)}
        onConfirm={() => {
          if (confirmRevoke) revoke.mutate(confirmRevoke.id);
          setConfirmRevoke(null);
        }}
        title={`Revoke '${confirmRevoke?.name ?? ''}'?`}
        description="Anything using this key stops working immediately."
        confirmLabel="Revoke"
        destructive
        loading={revoke.isPending}
      />
    </Card>
  );
}
