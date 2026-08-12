// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Boxes, Clock, Crosshair, MemoryStick, Puzzle, Rocket, Search, X } from 'lucide-react';

import { AttackCoverage } from '@/components/labs/AttackCoverage';
import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  ErrorState,
  Input,
  Modal,
  Select,
  Skeleton,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useDebounced } from '@/hooks/use-debounced';
import { useInstantiateTemplate, useLabTemplates, type TemplateFilters } from '@/hooks/use-labs';
import { LAB_CATEGORIES, LAB_DIFFICULTIES } from '@/lib/enums';
import { humanize } from '@/lib/utils';

export default function TemplatesPage() {
  const [filters, setFilters] = useState<TemplateFilters>({});
  const [query, setQuery] = useState('');
  // The list refetches per keystroke otherwise, and each one is a DB scan.
  const debouncedQuery = useDebounced(query, 250);

  const effective = useMemo<TemplateFilters>(
    () => ({ ...filters, q: debouncedQuery }),
    [filters, debouncedQuery],
  );

  const { data, isLoading, isError, refetch, isFetching } = useLabTemplates(effective);
  const instantiate = useInstantiateTemplate();
  const { can } = usePermission();
  const navigate = useNavigate();
  const [selected, setSelected] = useState<string | null>(null);

  const template = data?.items.find((item) => item.id === selected);
  const filtered = Boolean(filters.category || filters.difficulty || filters.tag || filters.attack);
  const narrowed = filtered || Boolean(debouncedQuery);

  const set = (patch: Partial<TemplateFilters>) => setFilters((prev) => ({ ...prev, ...patch }));

  const clear = () => {
    setFilters({});
    setQuery('');
  };

  return (
    <div>
      <PageHeader
        title="Lab templates"
        description="Reusable blueprints, including a catalog of well-known vulnerable targets. Instantiating one produces an ordinary lab you can edit freely."
      />

      {/* `items-start` so the filter card keeps its own height. Grid children
          stretch by default, which left it padded out with dead space to match
          the taller coverage widget beside it. */}
      <div className="mb-5 grid items-start gap-4 lg:grid-cols-[1fr_20rem]">
        <Card>
          <CardBody className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-[1fr_auto_auto]">
              <Input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search name, summary or description…"
                aria-label="Search templates"
                leftIcon={<Search className="h-4 w-4" />}
              />
              <Select
                value={filters.category ?? ''}
                onChange={(event) => set({ category: event.target.value })}
                aria-label="Filter by category"
                className="sm:w-48"
              >
                <option value="">All categories</option>
                {LAB_CATEGORIES.map((value) => (
                  <option key={value} value={value}>
                    {humanize(value)}
                  </option>
                ))}
              </Select>
              <Select
                value={filters.difficulty ?? ''}
                onChange={(event) => set({ difficulty: event.target.value })}
                aria-label="Filter by difficulty"
                className="sm:w-40"
              >
                <option value="">Any difficulty</option>
                {LAB_DIFFICULTIES.map((value) => (
                  <option key={value} value={value}>
                    {humanize(value)}
                  </option>
                ))}
              </Select>
            </div>

            {narrowed && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-faint">Filtering by</span>
                {filters.tag && (
                  <FilterChip label={`tag: ${filters.tag}`} onClear={() => set({ tag: '' })} />
                )}
                {filters.attack && (
                  <FilterChip
                    label={`ATT&CK: ${filters.attack}`}
                    onClear={() => set({ attack: '' })}
                  />
                )}
                {filters.category && (
                  <FilterChip
                    label={humanize(filters.category)}
                    onClear={() => set({ category: '' })}
                  />
                )}
                {filters.difficulty && (
                  <FilterChip
                    label={humanize(filters.difficulty)}
                    onClear={() => set({ difficulty: '' })}
                  />
                )}
                {debouncedQuery && (
                  <FilterChip label={`"${debouncedQuery}"`} onClear={() => setQuery('')} />
                )}
                <Button size="sm" variant="ghost" onClick={clear}>
                  Clear all
                </Button>
              </div>
            )}
          </CardBody>
        </Card>

        <AttackCoverage
          active={filters.attack}
          onSelect={(techniqueId) => set({ attack: techniqueId })}
        />
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-hidden>
          {Array.from({ length: 6 }, (_, index) => (
            <Card key={index} className="p-5">
              <Skeleton className="mb-3 h-4 w-2/3" />
              <Skeleton className="h-3 w-full" />
            </Card>
          ))}
        </div>
      ) : isError ? (
        <ErrorState title="Could not load templates" onRetry={() => void refetch()} />
      ) : !data?.items.length ? (
        <Card>
          <EmptyState
            icon={<Boxes className="h-6 w-6" />}
            title={narrowed ? 'No template matches those filters' : 'No templates available'}
            description={
              narrowed
                ? 'Try a broader search, or clear the filters to see everything installed.'
                : 'Built-in templates are installed on first boot. Plugins can contribute more.'
            }
            action={
              narrowed ? (
                <Button variant="secondary" onClick={clear}>
                  Clear filters
                </Button>
              ) : undefined
            }
          />
        </Card>
      ) : (
        <div
          className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3"
          aria-busy={isFetching || undefined}
        >
          {data.items.map((item) => (
            <Card key={item.id} className="flex flex-col transition-colors hover:border-strong">
              <CardBody className="flex-1">
                <div className="mb-2 flex items-start justify-between gap-2">
                  <h3 className="text-sm font-semibold">{item.name}</h3>
                  {item.is_builtin ? (
                    <Badge tone="neutral">built-in</Badge>
                  ) : item.source_plugin ? (
                    <Badge tone="info">
                      <Puzzle className="h-3 w-3" aria-hidden /> {item.source_plugin}
                    </Badge>
                  ) : null}
                </div>

                {item.summary && <p className="cf-truncate-2 text-xs text-muted">{item.summary}</p>}

                <div className="mt-3 flex flex-wrap gap-1.5">
                  <Badge tone="neutral">{humanize(item.category)}</Badge>
                  <Badge tone="neutral">{humanize(item.difficulty)}</Badge>
                  <Badge tone="neutral">
                    {item.service_count} service{item.service_count === 1 ? '' : 's'}
                  </Badge>
                </div>

                {item.tags.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {item.tags.slice(0, 5).map((tag) => (
                      <button
                        key={tag}
                        type="button"
                        onClick={() => set({ tag })}
                        className="text-[0.6875rem] text-faint underline decoration-dotted underline-offset-2 hover:text-accent"
                      >
                        #{tag}
                      </button>
                    ))}
                  </div>
                )}

                {item.attack.length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <Crosshair className="h-3 w-3 text-faint" aria-hidden />
                    {item.attack.slice(0, 4).map((technique) => (
                      <button key={technique} type="button" onClick={() => set({ attack: technique })}>
                        <Badge tone="neutral">{technique}</Badge>
                      </button>
                    ))}
                    {item.attack.length > 4 && (
                      <span className="text-[0.6875rem] text-faint">
                        +{item.attack.length - 4}
                      </span>
                    )}
                  </div>
                )}

                <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[0.6875rem] text-faint">
                  {item.estimated_memory_mb != null && (
                    <span className="flex items-center gap-1">
                      <MemoryStick className="h-3 w-3" aria-hidden /> ~{item.estimated_memory_mb} MB
                    </span>
                  )}
                  {item.estimated_duration_minutes != null && (
                    <span className="flex items-center gap-1">
                      <Clock className="h-3 w-3" aria-hidden /> ~{item.estimated_duration_minutes} min
                    </span>
                  )}
                  {item.usage_count > 0 && <span>used {item.usage_count}×</span>}
                </div>
              </CardBody>

              <div className="border-t border-subtle px-5 py-3">
                <Button
                  size="sm"
                  variant="secondary"
                  className="w-full"
                  disabled={!can('lab:create')}
                  onClick={() => setSelected(item.id)}
                  leftIcon={<Rocket className="h-3.5 w-3.5" />}
                >
                  Use this template
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={Boolean(template)}
        onClose={() => setSelected(null)}
        title={template?.name ?? ''}
        description={template?.summary ?? undefined}
        size="lg"
        footer={
          <>
            <Button variant="ghost" onClick={() => setSelected(null)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={instantiate.isPending}
              onClick={() =>
                template &&
                instantiate.mutate(
                  { templateId: template.id },
                  {
                    onSuccess: (lab) => {
                      setSelected(null);
                      navigate(`/labs/${lab.id}`);
                    },
                  },
                )
              }
            >
              Create lab
            </Button>
          </>
        }
      >
        {template && (
          <div className="space-y-4">
            {template.description && (
              <p className="whitespace-pre-line text-sm leading-relaxed text-muted">
                {template.description}
              </p>
            )}
            <div className="flex flex-wrap gap-1.5">
              <Badge tone="neutral">{humanize(template.category)}</Badge>
              <Badge tone="neutral">{humanize(template.difficulty)}</Badge>
              <Badge tone="neutral">v{template.version}</Badge>
              {template.author && <Badge tone="neutral">by {template.author}</Badge>}
            </div>

            {template.attack.length > 0 && (
              <div>
                <p className="mb-1.5 text-xs font-medium text-muted">ATT&amp;CK techniques</p>
                <div className="flex flex-wrap gap-1.5">
                  {template.attack.map((technique) => (
                    <Badge key={technique} tone="info">
                      {technique}
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            <p className="text-xs text-faint">
              The lab is created in <strong>draft</strong> status. Nothing is provisioned until you
              start it.
            </p>
          </div>
        )}
      </Modal>
    </div>
  );
}

function FilterChip({ label, onClear }: { label: string; onClear: () => void }) {
  return (
    <button
      type="button"
      onClick={onClear}
      className="inline-flex items-center gap-1 rounded-full border border-subtle bg-surface-raised px-2 py-0.5 text-[0.6875rem] text-content hover:border-strong"
    >
      {label}
      <X className="h-3 w-3 text-faint" aria-hidden />
      <span className="sr-only">Remove filter</span>
    </button>
  );
}
