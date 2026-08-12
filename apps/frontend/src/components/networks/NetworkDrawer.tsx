// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Per-network administration: settings, provisioning, and firewall rules.
 *
 * Firewall rules are only genuinely enforced on an isolated network — on a
 * routed one, traffic can leave by another path. The drawer says so where it
 * matters rather than letting someone build a rule set that does nothing.
 */

import { useEffect, useState } from 'react';
import { ArrowDown, ArrowUp, Play, Shield, Trash2 } from 'lucide-react';
import type { FirewallRule, Network } from '@cyberforge/shared-types';

import {
  Badge,
  Button,
  Checkbox,
  EmptyState,
  Input,
  KeyValue,
  Select,
  Skeleton,
} from '@/components/ui';
import { Collapse, Drawer } from '@/components/ui/controls';
import {
  useDeleteNetworkRule,
  useEffectiveRules,
  useProvisionNetwork,
  useUpdateNetwork,
  useUpdateNetworkRule,
} from '@/hooks/use-control';
import { useCreateFirewallRule, useFirewallRules } from '@/hooks/use-platform';
import { formatRelativeTime } from '@/lib/utils';

const ACTIONS = ['allow', 'deny'] as const;
const DIRECTIONS = ['ingress', 'egress'] as const;
const PROTOCOLS = ['any', 'tcp', 'udp', 'icmp'] as const;

function RuleRow({ networkId, rule }: { networkId: string; rule: FirewallRule }) {
  const update = useUpdateNetworkRule(networkId);
  const remove = useDeleteNetworkRule(networkId);

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-subtle px-3 py-2 text-xs">
      <Badge tone={rule.action === 'allow' ? 'success' : 'danger'}>{rule.action}</Badge>
      <Badge tone="neutral">{rule.direction}</Badge>
      <code className="font-mono">
        {rule.protocol ?? 'any'}
        {rule.port_range ? `/${rule.port_range}` : ''}
      </code>
      <span className="text-faint">
        {rule.source_cidr ?? 'any'} → {rule.destination_cidr ?? 'any'}
      </span>

      <div className="ml-auto flex items-center gap-1">
        <span className="text-faint">#{rule.priority}</span>
        <button
          type="button"
          aria-label={`Raise priority of rule ${rule.id}`}
          onClick={() =>
            update.mutate({ ruleId: rule.id, input: { priority: Math.max(rule.priority - 10, 0) } })
          }
          className="rounded p-1 text-faint hover:text-content"
        >
          <ArrowUp className="h-3 w-3" />
        </button>
        <button
          type="button"
          aria-label={`Lower priority of rule ${rule.id}`}
          onClick={() => update.mutate({ ruleId: rule.id, input: { priority: rule.priority + 10 } })}
          className="rounded p-1 text-faint hover:text-content"
        >
          <ArrowDown className="h-3 w-3" />
        </button>
        <Checkbox
          label=""
          aria-label={`Rule ${rule.id} enabled`}
          checked={rule.enabled}
          onChange={(event) =>
            update.mutate({ ruleId: rule.id, input: { enabled: event.target.checked } })
          }
        />
        <button
          type="button"
          aria-label={`Delete rule ${rule.id}`}
          onClick={() => remove.mutate(rule.id)}
          className="rounded p-1 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
        >
          <Trash2 className="h-3 w-3" />
        </button>
      </div>
    </div>
  );
}

function RulesSection({ network }: { network: Network }) {
  const { data: rules, isLoading } = useFirewallRules(network.id);
  const { data: effective } = useEffectiveRules(network.id);
  const create = useCreateFirewallRule(network.id);

  const [form, setForm] = useState({
    action: 'deny',
    direction: 'egress',
    protocol: 'any',
    port_range: '',
    source: '',
    destination: '',
    priority: '100',
    name: '',
  });

  return (
    <div className="space-y-4">
      {!network.internal && (
        <p
          role="alert"
          className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning"
        >
          This network is routed, so traffic can reach the host regardless of the rules below.
          Rules are only a real boundary on an isolated network.
        </p>
      )}

      {isLoading ? (
        <Skeleton className="h-20" />
      ) : !rules?.length ? (
        <EmptyState
          icon={<Shield className="h-6 w-6" />}
          title="No rules"
          description="Without rules, the network's isolation setting alone decides what is reachable."
        />
      ) : (
        <div className="space-y-1.5">
          {rules.map((rule) => (
            <RuleRow key={rule.id} networkId={network.id} rule={rule} />
          ))}
        </div>
      )}

      {effective && effective.length !== (rules?.length ?? 0) && (
        <p className="text-xs text-faint">
          {effective.length} effective rules after inheritance, from {rules?.length ?? 0} defined
          here.
        </p>
      )}

      <Collapse title="Add a rule">
        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-3">
            <Select
              label="Action"
              value={form.action}
              onChange={(event) => setForm({ ...form, action: event.target.value })}
            >
              {ACTIONS.map((entry) => (
                <option key={entry} value={entry}>
                  {entry}
                </option>
              ))}
            </Select>
            <Select
              label="Direction"
              value={form.direction}
              onChange={(event) => setForm({ ...form, direction: event.target.value })}
            >
              {DIRECTIONS.map((entry) => (
                <option key={entry} value={entry}>
                  {entry}
                </option>
              ))}
            </Select>
            <Select
              label="Protocol"
              value={form.protocol}
              onChange={(event) => setForm({ ...form, protocol: event.target.value })}
            >
              {PROTOCOLS.map((entry) => (
                <option key={entry} value={entry}>
                  {entry}
                </option>
              ))}
            </Select>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              label="Source"
              hint="CIDR or blank for any."
              className="font-mono text-xs"
              value={form.source}
              onChange={(event) => setForm({ ...form, source: event.target.value })}
              placeholder="10.0.0.0/24"
            />
            <Input
              label="Destination"
              className="font-mono text-xs"
              value={form.destination}
              onChange={(event) => setForm({ ...form, destination: event.target.value })}
              placeholder="0.0.0.0/0"
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              label="Ports"
              hint="e.g. 80 or 8000-8100."
              className="font-mono text-xs"
              value={form.port_range}
              onChange={(event) => setForm({ ...form, port_range: event.target.value })}
            />
            <Input
              label="Priority"
              hint="Lower is evaluated first."
              inputMode="numeric"
              value={form.priority}
              onChange={(event) => setForm({ ...form, priority: event.target.value })}
            />
          </div>

          <Button
            size="sm"
            variant="primary"
            loading={create.isPending}
            onClick={() =>
              create.mutate({
                action: form.action,
                direction: form.direction,
                protocol: form.protocol === 'any' ? null : form.protocol,
                port_range: form.port_range.trim() || null,
                name: form.name.trim() || `${form.action} ${form.direction}`,
                source_cidr: form.source.trim() || null,
                destination_cidr: form.destination.trim() || null,
                priority: Number(form.priority) || 100,
              })
            }
          >
            Add rule
          </Button>
        </div>
      </Collapse>
    </div>
  );
}

export function NetworkDrawer({
  network,
  onClose,
}: {
  network: Network | null;
  onClose: () => void;
}) {
  const update = useUpdateNetwork();
  const provision = useProvisionNetwork();

  const [description, setDescription] = useState('');
  const [internal, setInternal] = useState(true);

  useEffect(() => {
    if (!network) return;
    setDescription(network.description ?? '');
    setInternal(network.internal);
  }, [network]);

  if (!network) return null;

  const dirty = description !== (network.description ?? '') || internal !== network.internal;

  return (
    <Drawer
      open
      onClose={onClose}
      width="lg"
      title={network.name}
      description={network.subnet ?? undefined}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
          <Button
            variant="primary"
            disabled={!dirty}
            loading={update.isPending}
            onClick={() =>
              update.mutate(
                {
                  networkId: network.id,
                  input: { description: description.trim() || null, internal },
                },
                // Close on success. `network` is a snapshot held by the parent,
                // so it keeps its pre-save values after the mutation — leaving
                // the drawer open would show the old description with the Save
                // button still enabled, as though nothing had happened.
                { onSuccess: onClose },
              )
            }
          >
            Save changes
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div className="flex flex-wrap gap-2">
          <Badge tone={network.internal ? 'neutral' : 'info'}>
            {network.internal ? 'isolated' : 'routed'}
          </Badge>
          <Badge tone={network.docker_network_id ? 'success' : 'warning'} dot>
            {network.docker_network_id ? 'provisioned' : 'not provisioned'}
          </Badge>
          <Badge tone="neutral">{network.driver}</Badge>
        </div>

        <dl>
          <KeyValue label="Docker name">{network.docker_name ?? '—'}</KeyValue>
          <KeyValue label="Subnet">{network.subnet ?? 'auto'}</KeyValue>
          <KeyValue label="Last synced">
            {network.last_synced_at ? formatRelativeTime(network.last_synced_at) : 'never'}
          </KeyValue>
        </dl>

        {!network.docker_network_id && (
          <div>
            <Button
              size="sm"
              leftIcon={<Play className="h-3.5 w-3.5" />}
              loading={provision.isPending}
              onClick={() => provision.mutate(network.id)}
            >
              Provision in Docker
            </Button>
            <p className="mt-1.5 text-xs text-faint">
              The record exists but no Docker network backs it yet. Provisioning creates it now
              rather than waiting for a lab to start.
            </p>
          </div>
        )}

        <Input
          label="Description"
          value={description}
          onChange={(event) => setDescription(event.target.value)}
        />

        <Checkbox
          label="Isolated"
          hint="No route to the host or the internet. Changing this takes effect the next time the network is provisioned."
          checked={internal}
          onChange={(event) => setInternal(event.target.checked)}
        />

        <Collapse title="Firewall rules" defaultOpen>
          <RulesSection network={network} />
        </Collapse>
      </div>
    </Drawer>
  );
}
