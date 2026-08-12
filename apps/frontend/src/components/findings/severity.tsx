// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Severity presentation, in one place.
 *
 * Severity drives colour in several views (badges, statistics bars, the finding
 * table). Defining the mapping once keeps "critical" the same red everywhere —
 * inconsistent severity colouring in a security tool is actively misleading.
 */

import type { Severity } from '@cyberforge/shared-types';

import { Badge, type BadgeTone } from '@/components/ui';

export const SEVERITY_ORDER: Severity[] = ['critical', 'high', 'medium', 'low', 'info'];

/** Weights match the backend's `risk_score` so the UI cannot disagree with it. */
export const SEVERITY_WEIGHT: Record<Severity, number> = {
  critical: 10,
  high: 6,
  medium: 3,
  low: 1,
  info: 0,
};

const SEVERITY_CLASSES: Record<Severity, string> = {
  critical: 'bg-red-500/15 text-red-300 ring-red-500/30',
  high: 'bg-orange-500/15 text-orange-300 ring-orange-500/30',
  medium: 'bg-amber-500/15 text-amber-300 ring-amber-500/30',
  low: 'bg-sky-500/15 text-sky-300 ring-sky-500/30',
  info: 'bg-slate-500/15 text-slate-300 ring-slate-500/30',
};

const SEVERITY_BAR: Record<Severity, string> = {
  critical: 'bg-red-500',
  high: 'bg-orange-500',
  medium: 'bg-amber-500',
  low: 'bg-sky-500',
  info: 'bg-slate-500',
};

export function severityClass(severity: string): string {
  return SEVERITY_CLASSES[severity as Severity] ?? SEVERITY_CLASSES.info;
}

export function severityBarClass(severity: string): string {
  return SEVERITY_BAR[severity as Severity] ?? SEVERITY_BAR.info;
}

export function SeverityBadge({ severity, score }: { severity: string; score?: number | null }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium uppercase tracking-wide ring-1 ring-inset ${severityClass(severity)}`}
    >
      {severity}
      {typeof score === 'number' && (
        <span className="font-mono text-[0.65rem] opacity-80">{score.toFixed(1)}</span>
      )}
    </span>
  );
}

const STATUS_TONE: Record<string, BadgeTone> = {
  open: 'danger',
  confirmed: 'danger',
  remediated: 'success',
  accepted_risk: 'warning',
  false_positive: 'neutral',
  duplicate: 'neutral',
};

export function FindingStatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={STATUS_TONE[status] ?? 'neutral'}>{status.replace(/_/g, ' ')}</Badge>
  );
}

const ENGAGEMENT_TONE: Record<string, BadgeTone> = {
  draft: 'neutral',
  scoping: 'info',
  active: 'success',
  reporting: 'warning',
  complete: 'neutral',
  cancelled: 'danger',
};

export function EngagementStatusBadge({ status }: { status: string }) {
  return <Badge tone={ENGAGEMENT_TONE[status] ?? 'neutral'}>{status}</Badge>;
}

/**
 * Stacked severity bar.
 *
 * Renders nothing when there are no findings — an empty bar reads as "we
 * measured and found zero", which is different from "nothing recorded yet".
 */
export function SeverityBar({ counts }: { counts: Record<string, number> }) {
  const total = SEVERITY_ORDER.reduce((sum, name) => sum + (counts[name] ?? 0), 0);
  if (total === 0) return null;

  return (
    <div
      className="flex h-2 w-full overflow-hidden rounded-full bg-surface-hover"
      role="img"
      aria-label={SEVERITY_ORDER.filter((name) => counts[name])
        .map((name) => `${counts[name]} ${name}`)
        .join(', ')}
    >
      {SEVERITY_ORDER.map((name) => {
        const count = counts[name] ?? 0;
        if (!count) return null;
        return (
          <div
            key={name}
            className={severityBarClass(name)}
            style={{ width: `${(count / total) * 100}%` }}
          />
        );
      })}
    </div>
  );
}
