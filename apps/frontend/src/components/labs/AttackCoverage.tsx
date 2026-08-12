// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Which MITRE ATT&CK techniques the installed templates actually exercise.
 *
 * The number worth showing is not "how many techniques we cover" — that is
 * flattering and useless — but how many templates carry *no* mapping at all.
 * That gap is the honest measure of how complete the mapping is, so it is
 * stated on the face of the widget rather than buried.
 */

import { Crosshair } from 'lucide-react';

import { Badge, Card, CardBody, CardHeader, CardTitle, Skeleton } from '@/components/ui';
import { useAttackCoverage } from '@/hooks/use-labs';

export interface AttackCoverageProps {
  /** Currently filtered technique, so the active one can be marked. */
  active?: string;
  /** Clicking a technique filters the template list by it. */
  onSelect?: (techniqueId: string) => void;
  /** Techniques to show before collapsing. The full list is long and mostly tail. */
  limit?: number;
}

export function AttackCoverage({ active, onSelect, limit = 12 }: AttackCoverageProps) {
  const { data, isLoading, isError } = useAttackCoverage();

  if (isError) return null; // a coverage summary is never worth an error state

  const techniques = data?.techniques ?? [];
  // Most-covered first: the tail is a long list of single-template techniques.
  const ranked = [...techniques].sort((a, b) => b.count - a.count).slice(0, limit);
  const untagged = data ? data.template_count - data.templates_tagged : 0;

  return (
    <Card>
      <CardHeader className="flex items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-sm">
          <Crosshair className="h-4 w-4 text-accent" aria-hidden />
          ATT&amp;CK coverage
        </CardTitle>
        {data && (
          <span className="text-xs text-faint">
            {data.technique_count} technique{data.technique_count === 1 ? '' : 's'}
          </span>
        )}
      </CardHeader>

      <CardBody>
        {isLoading ? (
          <div className="flex flex-wrap gap-1.5" aria-hidden>
            {Array.from({ length: 8 }, (_, index) => (
              <Skeleton key={index} className="h-6 w-16" />
            ))}
          </div>
        ) : !ranked.length ? (
          <p className="text-xs text-faint">
            No template declares a technique yet. Add ATT&amp;CK ids to a template to see coverage
            here.
          </p>
        ) : (
          <>
            <ul className="flex flex-wrap gap-1.5">
              {ranked.map((technique) => {
                const isActive = technique.technique_id === active;
                return (
                  <li key={technique.technique_id}>
                    <button
                      type="button"
                      onClick={() => onSelect?.(isActive ? '' : technique.technique_id)}
                      disabled={!onSelect}
                      aria-pressed={isActive}
                      title={technique.templates.map((t) => t.name).join(', ')}
                      className="rounded-full transition-opacity disabled:cursor-default enabled:hover:opacity-80"
                    >
                      <Badge tone={isActive ? 'info' : 'neutral'}>
                        {technique.technique_id}
                        <span className="ml-1 text-faint">{technique.count}</span>
                      </Badge>
                    </button>
                  </li>
                );
              })}
            </ul>

            {untagged > 0 && (
              <p className="mt-3 text-xs text-faint">
                {untagged} of {data?.template_count} templates carry no technique mapping, so this
                is a floor rather than a full picture.
              </p>
            )}
          </>
        )}
      </CardBody>
    </Card>
  );
}
