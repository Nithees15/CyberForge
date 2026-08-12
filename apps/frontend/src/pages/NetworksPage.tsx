// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { type FormEvent, useState } from 'react';
import { Network as NetworkIcon, Plus, ShieldCheck, SlidersHorizontal, Trash2 } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  Checkbox,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Input,
  Modal,
  Select,
  Skeleton,
  Tooltip,
} from '@/components/ui';
import { TruncationNotice } from '@/components/ui/controls';
import type { Network } from '@cyberforge/shared-types';

import { NetworkDrawer } from '@/components/networks/NetworkDrawer';
import { TopologyView } from '@/components/networks/TopologyView';
import { usePermission } from '@/hooks/use-auth';
import { useCreateNetwork, useDeleteNetwork, useNetworks } from '@/hooks/use-platform';

function CreateNetworkModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const createNetwork = useCreateNetwork();
  const [name, setName] = useState('');
  const [subnet, setSubnet] = useState('');
  const [driver, setDriver] = useState('bridge');
  const [internal, setInternal] = useState(true);
  const [provision, setProvision] = useState(true);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    createNetwork.mutate(
      {
        name: name.trim(),
        driver,
        internal,
        provision,
        ...(subnet.trim() ? { subnet: subnet.trim() } : {}),
      },
      {
        onSuccess: () => {
          setName('');
          setSubnet('');
          onClose();
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Create a network"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={createNetwork.isPending} disabled={!name.trim()}>
            Create network
          </Button>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <Input
          label="Name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="lab-internal"
          required
          autoFocus
        />
        <Input
          label="Subnet (CIDR)"
          value={subnet}
          onChange={(event) => setSubnet(event.target.value)}
          placeholder="172.28.0.0/24"
          hint="Optional — Docker allocates one if you leave this blank. Overlapping subnets are rejected."
        />
        <Select label="Driver" value={driver} onChange={(event) => setDriver(event.target.value)}>
          <option value="bridge">bridge</option>
          <option value="macvlan">macvlan</option>
          <option value="ipvlan">ipvlan</option>
          <option value="none">none</option>
        </Select>

        <Checkbox
          label="Isolated (internal)"
          hint="No route to the host or the internet. This is the safe default for security labs and the mechanism that makes firewall rules genuinely enforced."
          checked={internal}
          onChange={(event) => setInternal(event.target.checked)}
        />
        <Checkbox
          label="Create in Docker immediately"
          hint="Uncheck to record the definition without provisioning it yet."
          checked={provision}
          onChange={(event) => setProvision(event.target.checked)}
        />
      </form>
    </Modal>
  );
}


export default function NetworksPage() {
  const [createOpen, setCreateOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [managing, setManaging] = useState<Network | null>(null);
  const { can } = usePermission();
  const { data, isLoading, isError, refetch } = useNetworks({ page_size: 50 });
  const deleteNetwork = useDeleteNetwork();

  return (
    <div className="space-y-5">
      <PageHeader
        title="Networks"
        description="Virtual networks backing your labs. Isolated networks have no route to the host or the internet."
        actions={
          can('network:write') && (
            <Button
              variant="primary"
              size="sm"
              leftIcon={<Plus className="h-4 w-4" />}
              onClick={() => setCreateOpen(true)}
            >
              New network
            </Button>
          )
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Topology</CardTitle>
        </CardHeader>
        <CardBody>
          <TopologyView />
        </CardBody>
      </Card>

      {isLoading ? (
        <Skeleton className="h-48" />
      ) : isError ? (
        <ErrorState title="Could not load networks" onRetry={() => void refetch()} />
      ) : !data?.items.length ? (
        <Card>
          <EmptyState
            icon={<NetworkIcon className="h-6 w-6" />}
            title="No networks defined"
            description="Starting a lab creates an isolated network automatically. You can also define shared networks here."
          />
        </Card>
      ) : (
        <Card>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-subtle text-[0.625rem] uppercase tracking-wide text-faint">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Name</th>
                  <th className="px-4 py-2.5 font-medium">Driver</th>
                  <th className="px-4 py-2.5 font-medium">Subnet</th>
                  <th className="px-4 py-2.5 font-medium">Isolation</th>
                  <th className="px-4 py-2.5 font-medium">Provisioned</th>
                  <th className="px-4 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {data.items.map((network) => (
                  <tr key={network.id} className="transition-colors hover:bg-surface-hover">
                    <td className="px-4 py-2.5 font-medium">
                      {/* The name is the primary way in. `NetworkDrawer` — the
                          whole isolation and firewall-rule editor — had no
                          trigger at all, so none of it was reachable. */}
                      <button
                        type="button"
                        onClick={() => setManaging(network)}
                        className="rounded text-left transition-colors hover:text-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                      >
                        {network.name}
                      </button>
                    </td>
                    <td className="px-4 py-2.5 text-muted">{network.driver}</td>
                    <td className="px-4 py-2.5 font-mono text-[0.6875rem] text-muted">
                      {network.subnet ?? '—'}
                    </td>
                    <td className="px-4 py-2.5">
                      <Tooltip
                        label={
                          network.internal
                            ? 'No route to the host or the internet.'
                            : 'Routed — containers can reach the host network.'
                        }
                      >
                        <Badge tone={network.internal ? 'success' : 'warning'}>
                          <ShieldCheck className="h-3 w-3" aria-hidden />
                          {network.isolation_level}
                        </Badge>
                      </Tooltip>
                    </td>
                    <td className="px-4 py-2.5">
                      <Badge tone={network.is_provisioned ? 'success' : 'neutral'} dot>
                        {network.is_provisioned ? 'yes' : 'declared only'}
                      </Badge>
                    </td>
                    <td className="px-4 py-2.5">
                      <div className="flex items-center justify-end gap-1">
                        <Button
                          size="icon-sm"
                          variant="ghost"
                          aria-label={`Manage ${network.name}`}
                          onClick={() => setManaging(network)}
                        >
                          <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden />
                        </Button>
                        {can('network:delete') && (
                          <Button
                            size="icon-sm"
                            variant="ghost"
                            aria-label={`Delete ${network.name}`}
                            onClick={() => setConfirmDelete(network.id)}
                          >
                            <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <TruncationNotice shown={data.items.length} total={data.meta.total} noun="networks" />
        </Card>
      )}

      <CreateNetworkModal open={createOpen} onClose={() => setCreateOpen(false)} />

      <NetworkDrawer network={managing} onClose={() => setManaging(null)} />

      <ConfirmDialog
        open={confirmDelete !== null}
        onClose={() => setConfirmDelete(null)}
        onConfirm={() => {
          if (confirmDelete) deleteNetwork.mutate({ networkId: confirmDelete });
          setConfirmDelete(null);
        }}
        title="Delete this network?"
        description="The Docker network is removed. Deletion is refused while containers are still attached."
        confirmLabel="Delete"
        destructive
        loading={deleteNetwork.isPending}
      />
    </div>
  );
}
