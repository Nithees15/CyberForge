// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Lab networking.
 *
 * Every network a service references is listed here with its isolation. That
 * matters because the two are coupled: Docker accepts a published port on an
 * internal network and then never routes it, so the lab starts, reports
 * `running`, and the port does nothing. CyberForge refuses that combination at
 * start time (ADR-0033) — this panel is where you resolve it.
 */

import { useEffect, useState } from 'react';
import { AlertTriangle, Globe, Lock, Plus, Trash2 } from 'lucide-react';
import type { LabNetworkSpec, LabService } from '@cyberforge/shared-types';

import { Badge, Button, Card, CardBody, CardHeader, CardTitle, Input, Select } from '@/components/ui';

/** Networks referenced by at least one service, whether declared or not. */
function referencedNetworks(services: LabService[]): string[] {
  const names = new Set<string>();
  for (const service of services) {
    for (const name of service.networks?.length ? service.networks : ['default']) {
      names.add(name);
    }
  }
  return [...names].sort();
}

function servicesPublishingOn(services: LabService[], network: string): LabService[] {
  return services.filter((service) => {
    const attached = service.networks?.length ? service.networks : ['default'];
    return attached.includes(network) && (service.ports ?? []).some((port) => port.host);
  });
}

export function NetworkingPanel({
  services,
  spec,
  onChange,
  saving,
  editable,
}: {
  services: LabService[];
  spec: LabNetworkSpec[];
  onChange: (next: LabNetworkSpec[]) => void;
  saving?: boolean;
  editable: boolean;
}) {
  const referenced = referencedNetworks(services);
  const [draft, setDraft] = useState<LabNetworkSpec[]>(spec);
  const [newName, setNewName] = useState('');

  useEffect(() => setDraft(spec), [spec]);

  // A network a service uses but the lab never declared defaults to isolated,
  // which is what the backend assumes. Showing it explicitly means the user is
  // never surprised by a network they did not know existed.
  const rows: LabNetworkSpec[] = referenced.map(
    (name) =>
      draft.find((entry) => entry.name === name) ?? {
        name,
        internal: true,
        subnet: null,
        description: null,
      },
  );
  const extra = draft.filter((entry) => !referenced.includes(entry.name));
  const all = [...rows, ...extra];

  const dirty = JSON.stringify(all) !== JSON.stringify(spec);

  const setNetwork = (name: string, patch: Partial<LabNetworkSpec>) => {
    const next = all.map((entry) => (entry.name === name ? { ...entry, ...patch } : entry));
    setDraft(next);
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Networking ({all.length})</CardTitle>
        {editable && dirty && (
          <Button size="sm" variant="primary" loading={saving} onClick={() => onChange(all)}>
            Save networking
          </Button>
        )}
      </CardHeader>

      <CardBody className="space-y-3">
        {all.length === 0 && (
          <p className="text-sm text-faint">
            No networks yet. One is created automatically when a service references it.
          </p>
        )}

        {all.map((network) => {
          const publishers = servicesPublishingOn(services, network.name);
          const trapped = network.internal && publishers.length > 0;

          return (
            <div
              key={network.name}
              className={`rounded-lg border px-3 py-3 ${
                trapped ? 'border-warning/40 bg-warning-soft/30' : 'border-subtle'
              }`}
            >
              <div className="flex flex-wrap items-center gap-2">
                {network.internal ? (
                  <Lock className="h-4 w-4 shrink-0 text-faint" aria-hidden />
                ) : (
                  <Globe className="h-4 w-4 shrink-0 text-info" aria-hidden />
                )}
                <span className="font-mono text-sm">{network.name}</span>

                {editable ? (
                  <Select
                    aria-label={`Isolation for ${network.name}`}
                    className="w-40"
                    value={network.internal ? 'isolated' : 'routed'}
                    onChange={(event) =>
                      setNetwork(network.name, { internal: event.target.value === 'isolated' })
                    }
                  >
                    <option value="isolated">Isolated</option>
                    <option value="routed">Routed</option>
                  </Select>
                ) : (
                  <Badge tone={network.internal ? 'neutral' : 'info'}>
                    {network.internal ? 'isolated' : 'routed'}
                  </Badge>
                )}

                {editable && !referenced.includes(network.name) && (
                  <button
                    type="button"
                    aria-label={`Remove ${network.name}`}
                    className="ml-auto rounded p-1 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
                    onClick={() => setDraft(all.filter((entry) => entry.name !== network.name))}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>

              <p className="mt-1.5 text-xs text-faint">
                {network.internal
                  ? 'No route to or from the host. The right default for a security lab.'
                  : 'Reachable from the host. Required for any service that publishes a port.'}
              </p>

              {trapped && (
                <div
                  role="alert"
                  className="mt-2 flex gap-2 rounded-lg border border-warning/40 bg-warning-soft px-3 py-2 text-xs text-warning"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                  <span>
                    <strong>{publishers.map((s) => s.name).join(', ')}</strong>{' '}
                    {publishers.length > 1 ? 'publish' : 'publishes'} a host port on this isolated
                    network. Docker would accept it and never route it, so starting the lab is
                    refused. Switch this network to <strong>routed</strong>, or remove the host
                    port.
                  </span>
                </div>
              )}
            </div>
          );
        })}

        {editable && (
          <form
            className="flex gap-2 pt-1"
            onSubmit={(event) => {
              event.preventDefault();
              const name = newName.trim().toLowerCase();
              if (!name || all.some((entry) => entry.name === name)) return;
              setDraft([...all, { name, internal: true, subnet: null, description: null }]);
              setNewName('');
            }}
          >
            <Input
              aria-label="New network name"
              className="flex-1 font-mono text-xs"
              placeholder="dmz"
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
            />
            <Button type="submit" size="sm" leftIcon={<Plus className="h-3.5 w-3.5" />}>
              Declare network
            </Button>
          </form>
        )}
      </CardBody>
    </Card>
  );
}
