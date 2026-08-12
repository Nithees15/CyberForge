// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Lab status badge — one place that maps status to colour and meaning. */

import type { LabStatus } from '@cyberforge/shared-types';

import { Badge, type BadgeTone, Tooltip } from '@/components/ui';

const STATUS: Record<LabStatus, { tone: BadgeTone; label: string; help: string }> = {
  draft: {
    tone: 'neutral',
    label: 'Draft',
    help: 'Defined but never provisioned. No resources are allocated.',
  },
  provisioning: {
    tone: 'info',
    label: 'Provisioning',
    help: 'Creating networks and containers.',
  },
  running: {
    tone: 'success',
    label: 'Running',
    help: 'All services are up.',
  },
  sleeping: {
    tone: 'info',
    label: 'Sleeping',
    help: 'Containers are paused — CPU is free, memory is retained, in-container state survives.',
  },
  stopping: {
    tone: 'warning',
    label: 'Stopping',
    help: 'Shutting containers down.',
  },
  stopped: {
    tone: 'neutral',
    label: 'Stopped',
    help: 'Containers are stopped — memory is free, volumes are retained.',
  },
  archived: {
    tone: 'neutral',
    label: 'Archived',
    help: 'Read-only. Runtime resources released; definition and snapshots kept.',
  },
  error: {
    tone: 'danger',
    label: 'Error',
    help: 'The last lifecycle operation failed. See the status message.',
  },
};

export function LabStatusBadge({ status, withHelp = true }: { status: LabStatus; withHelp?: boolean }) {
  const config = STATUS[status] ?? STATUS.error;
  const badge = (
    <Badge tone={config.tone} dot>
      {config.label}
    </Badge>
  );
  return withHelp ? <Tooltip label={config.help}>{badge}</Tooltip> : badge;
}

export function statusHelp(status: LabStatus): string {
  return (STATUS[status] ?? STATUS.error).help;
}
