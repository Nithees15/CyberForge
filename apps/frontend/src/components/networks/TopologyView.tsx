// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Lab and network topology.
 *
 * Extracted from `NetworksPage`, where it was a private function and therefore
 * only ever visible on the global Networks page. The isolation model is the
 * thing that has caused the most confusion in practice — a published port on an
 * internal network silently does nothing (ADR-0033) — and it is far easier to
 * see than to read about, so the same view now takes a `labId` and appears on
 * the lab it describes.
 *
 * Deliberately not a graph library. Boxes for networks, containers listed
 * inside them: at this scale that communicates the same information as a
 * force-directed layout, with no dependency, no layout jitter between renders,
 * and no canvas to make accessible. Consistent with the hand-rolled `Sparkline`.
 */

import { Network as NetworkIcon } from 'lucide-react';

import { Badge, EmptyState, Skeleton } from '@/components/ui';
import { useTopology } from '@/hooks/use-platform';
import { cn } from '@/lib/utils';

export function TopologyView({ labId }: { labId?: string }) {
  const { data, isLoading } = useTopology(labId);

  if (isLoading) return <Skeleton className="h-48" />;
  if (!data) return null;

  const networks = data.nodes.filter((node) => node.kind === 'network');
  const containers = data.nodes.filter((node) => node.kind === 'container');

  const attachments = new Map<string, typeof containers>();
  for (const edge of data.edges) {
    if (edge.kind !== 'attachment') continue;
    const list = attachments.get(edge.target) ?? [];
    const container = containers.find((node) => node.id === edge.source);
    if (container) list.push(container);
    attachments.set(edge.target, list);
  }

  if (!networks.length) {
    return (
      <EmptyState
        icon={<NetworkIcon className="h-6 w-6" />}
        title="Nothing to visualise yet"
        description={
          labId
            ? 'Start this lab and its networks will appear here.'
            : 'Create a network, or start a lab — CyberForge provisions an isolated network automatically.'
        }
      />
    );
  }

  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {networks.map((network) => {
        const attached = attachments.get(network.id) ?? [];
        const internal = Boolean(network.detail['internal']);
        return (
          <div
            key={network.id}
            className={cn(
              'rounded-xl border p-4',
              internal
                ? 'border-success/40 bg-success-soft/30'
                : 'border-warning/40 bg-warning-soft/30',
            )}
          >
            <div className="mb-2 flex items-start justify-between gap-2">
              <p className="truncate text-xs font-semibold">{network.label}</p>
              {/* Routed is the warning colour, not isolated: isolated is the
                  safe default, and a routed lab network is the one worth
                  noticing. */}
              <Badge tone={internal ? 'success' : 'warning'}>
                {internal ? 'isolated' : 'routed'}
              </Badge>
            </div>
            <p className="font-mono text-[0.625rem] text-faint">
              {(network.detail['subnet'] as string | null) ?? 'auto-assigned'}
            </p>

            <div className="mt-3 space-y-1">
              {attached.length === 0 ? (
                <p className="text-[0.625rem] text-faint">No containers attached</p>
              ) : (
                attached.map((container) => (
                  <div
                    key={container.id}
                    className="flex items-center justify-between gap-2 rounded-md bg-surface px-2 py-1"
                  >
                    <span className="truncate text-[0.625rem]">{container.label}</span>
                    <span className="shrink-0 font-mono text-[0.5625rem] text-faint">
                      {(container.detail['ipv4_address'] as string | null)?.split('/')[0] ?? ''}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
