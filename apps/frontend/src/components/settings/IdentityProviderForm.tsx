// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Identity provider configuration.
 *
 * The client secret is write-only: it is encrypted at rest and no endpoint
 * returns it, so editing an existing provider leaves the field blank and only
 * sends a new value when one is typed. Providers are created disabled, because
 * a half-configured provider on the login screen is worse than none.
 */

import { useEffect, useState } from 'react';
import type { IdentityProvider } from '@cyberforge/shared-types';

import { Button, Checkbox, Input, Select } from '@/components/ui';
import { Drawer, KeyValueEditor, ListEditor } from '@/components/ui/controls';
import {
  useCreateIdentityProvider,
  useDeleteIdentityProvider,
  useUpdateIdentityProvider,
} from '@/hooks/use-control';

const ROLES = ['administrator', 'instructor', 'researcher', 'student', 'guest'] as const;

export function IdentityProviderForm({
  open,
  provider,
  onClose,
}: {
  open: boolean;
  provider?: IdentityProvider | null;
  onClose: () => void;
}) {
  const create = useCreateIdentityProvider();
  const update = useUpdateIdentityProvider();
  const remove = useDeleteIdentityProvider();

  const [form, setForm] = useState({
    slug: '',
    name: '',
    issuer: '',
    client_id: '',
    client_secret: '',
    default_role: 'student',
    auto_provision: true,
    enabled: false,
  });
  const [scopes, setScopes] = useState<string[]>(['openid', 'profile', 'email']);
  const [domains, setDomains] = useState<string[]>([]);
  const [groupMap, setGroupMap] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!open) return;
    if (provider) {
      setForm({
        slug: provider.slug,
        name: provider.name,
        issuer: provider.issuer,
        client_id: provider.client_id,
        client_secret: '',
        default_role: provider.default_role,
        auto_provision: provider.auto_provision,
        enabled: provider.enabled,
      });
      setScopes([...provider.scopes]);
      setDomains([...provider.allowed_domains]);
      setGroupMap(
        Object.fromEntries(
          Object.entries((provider.role_mapping?.groups as Record<string, string>) ?? {}),
        ),
      );
    } else {
      setForm({
        slug: '',
        name: '',
        issuer: '',
        client_id: '',
        client_secret: '',
        default_role: 'student',
        auto_provision: true,
        enabled: false,
      });
      setScopes(['openid', 'profile', 'email']);
      setDomains([]);
      setGroupMap({});
    }
  }, [open, provider]);

  const submit = () => {
    const shared = {
      name: form.name.trim(),
      scopes,
      allowed_domains: domains,
      role_mapping: Object.keys(groupMap).length ? { groups: groupMap } : {},
      default_role: form.default_role,
      auto_provision: form.auto_provision,
      enabled: form.enabled,
    };

    if (provider) {
      update.mutate(
        {
          providerId: provider.id,
          // Only send the secret when one was typed — an empty string would
          // overwrite a working secret with nothing.
          input: form.client_secret ? { ...shared, client_secret: form.client_secret } : shared,
        },
        { onSuccess: onClose },
      );
    } else {
      create.mutate(
        {
          ...shared,
          slug: form.slug.trim().toLowerCase(),
          issuer: form.issuer.trim(),
          client_id: form.client_id.trim(),
          client_secret: form.client_secret,
        },
        { onSuccess: onClose },
      );
    }
  };

  const valid = provider
    ? form.name.trim().length > 0
    : form.slug.trim() && form.name.trim() && form.issuer.trim() && form.client_id.trim() && form.client_secret;

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width="lg"
      title={provider ? `Edit ${provider.name}` : 'Add an identity provider'}
      description="OpenID Connect, authorization-code flow with PKCE."
      footer={
        <>
          {provider && (
            <Button
              variant="danger"
              className="mr-auto"
              loading={remove.isPending}
              onClick={() => remove.mutate(provider.id, { onSuccess: onClose })}
            >
              Remove
            </Button>
          )}
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={!valid}
            loading={create.isPending || update.isPending}
            onClick={submit}
          >
            {provider ? 'Save' : 'Add provider'}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        {!provider && (
          <Input
            label="Slug"
            hint="Used in the callback URL. Lowercase, 3–64 characters."
            className="font-mono text-xs"
            value={form.slug}
            onChange={(event) => setForm({ ...form, slug: event.target.value })}
            placeholder="okta"
          />
        )}

        <Input
          label="Display name"
          hint="Shown on the sign-in button."
          value={form.name}
          onChange={(event) => setForm({ ...form, name: event.target.value })}
          placeholder="Okta"
        />

        {!provider && (
          <>
            <Input
              label="Issuer"
              hint="Must be HTTPS, except http://localhost for development."
              className="font-mono text-xs"
              value={form.issuer}
              onChange={(event) => setForm({ ...form, issuer: event.target.value })}
              placeholder="https://example.okta.com"
            />
            <Input
              label="Client ID"
              className="font-mono text-xs"
              value={form.client_id}
              onChange={(event) => setForm({ ...form, client_id: event.target.value })}
            />
          </>
        )}

        <Input
          label="Client secret"
          type="password"
          hint={
            provider
              ? 'Encrypted at rest and never returned. Leave blank to keep the current secret.'
              : 'Encrypted at rest with a key derived from the application secret.'
          }
          value={form.client_secret}
          onChange={(event) => setForm({ ...form, client_secret: event.target.value })}
        />

        <ListEditor
          label="Scopes"
          hint="openid is required. Add groups if you map roles from a group claim."
          value={scopes}
          onChange={setScopes}
          placeholder="groups"
        />

        <ListEditor
          label="Allowed email domains"
          hint="Restricts who may sign in through this provider. Empty means no restriction."
          value={domains}
          onChange={setDomains}
          placeholder="example.com"
        />

        <KeyValueEditor
          label="Group to role mapping"
          hint="Provider group name on the left, CyberForge role on the right. First match wins."
          value={groupMap}
          onChange={setGroupMap}
          keyPlaceholder="cyberforge-admins"
          valuePlaceholder="administrator"
        />

        <Select
          label="Default role"
          hint="Applied when no mapping matches."
          value={form.default_role}
          onChange={(event) => setForm({ ...form, default_role: event.target.value })}
        >
          {ROLES.map((role) => (
            <option key={role} value={role}>
              {role}
            </option>
          ))}
        </Select>

        <Checkbox
          label="Create users on first sign-in"
          hint="When off, only accounts that already exist can authenticate through this provider."
          checked={form.auto_provision}
          onChange={(event) => setForm({ ...form, auto_provision: event.target.checked })}
        />

        <Checkbox
          label="Enabled"
          hint="Test discovery before enabling — a broken provider on the login screen affects everyone."
          checked={form.enabled}
          onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
        />
      </div>
    </Drawer>
  );
}
