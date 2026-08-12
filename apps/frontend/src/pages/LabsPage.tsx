// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { type FormEvent, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import type { LabCategory, LabDifficulty } from '@cyberforge/shared-types';
import {
  Boxes,
  FlaskConical,
  Plus,
  Search,
  Star,
  Upload,
} from 'lucide-react';

import { LabStatusBadge } from '@/components/LabStatusBadge';
import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Input,
  Modal,
  Select,
  Skeleton,
  Textarea,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useLabActionAnywhere } from '@/hooks/use-control';
import {
  type LabFilters,
  useCreateLab,
  useImportLab,
  useLabs,
  useToggleFavorite,
} from '@/hooks/use-labs';
import { LAB_CATEGORIES, LAB_DIFFICULTIES } from '@/lib/enums';
import { cn, formatRelativeTime, humanize } from '@/lib/utils';

// Not the full `LabStatus` union: `provisioning` and `stopping` are transient,
// and filtering by them returns a list that is already wrong by the time it
// renders. That is a product decision, so it stays here rather than in the
// shared enum lists.
const STATUSES = [
  'draft',
  'provisioning',
  'running',
  'sleeping',
  'stopped',
  'archived',
  'error',
] as const;

function CreateLabModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const createLab = useCreateLab();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [category, setCategory] = useState<string>('general');
  const [difficulty, setDifficulty] = useState<string>('beginner');

  const submit = (event: FormEvent) => {
    event.preventDefault();
    createLab.mutate(
      {
        name: name.trim(),
        description: description.trim() || null,
        category: category as LabCategory,
        difficulty: difficulty as LabDifficulty,
        services: [],
      },
      {
        onSuccess: () => {
          setName('');
          setDescription('');
          onClose();
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Create a lab"
      description="The lab starts in draft. Add services, then start it when you're ready."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={submit}
            loading={createLab.isPending}
            disabled={!name.trim()}
          >
            Create lab
          </Button>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <Input
          label="Name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Web application assessment"
          required
          autoFocus
        />
        <Textarea
          label="Description"
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={3}
          placeholder="What is this lab for?"
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <Select label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
            {LAB_CATEGORIES.map((value) => (
              <option key={value} value={value}>
                {humanize(value)}
              </option>
            ))}
          </Select>
          <Select label="Difficulty" value={difficulty} onChange={(e) => setDifficulty(e.target.value)}>
            {LAB_DIFFICULTIES.map((value) => (
              <option key={value} value={value}>
                {humanize(value)}
              </option>
            ))}
          </Select>
        </div>
      </form>
    </Modal>
  );
}

function ImportLabModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const importLab = useImportLab();
  const [error, setError] = useState<string | null>(null);

  const onFile = async (file: File) => {
    setError(null);
    try {
      const parsed = JSON.parse(await file.text()) as Record<string, unknown>;
      if (!parsed['lab']) {
        setError('This file is not a CyberForge lab export — it has no "lab" section.');
        return;
      }
      importLab.mutate(parsed, { onSuccess: () => onClose() });
    } catch {
      setError('Could not parse the file. A lab export is a JSON document.');
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Import a lab"
      description="Select a JSON document produced by the export action."
    >
      <div className="space-y-3">
        <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-subtle px-6 py-10 text-center transition-colors hover:border-accent">
          <Upload className="h-6 w-6 text-faint" aria-hidden />
          <span className="text-sm font-medium">Choose a .json export</span>
          <span className="text-xs text-faint">
            Imported labs are always created as private drafts.
          </span>
          <input
            type="file"
            accept="application/json,.json"
            className="sr-only"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void onFile(file);
            }}
          />
        </label>
        {error && (
          <p role="alert" className="text-xs text-danger">
            {error}
          </p>
        )}
      </div>
    </Modal>
  );
}

function LabCard({
  lab,
  onToggleFavorite,
  onUnarchive,
}: {
  lab: import('@cyberforge/shared-types').LabSummary;
  onToggleFavorite: (lab: import('@cyberforge/shared-types').LabSummary) => void;
  onUnarchive?: (lab: import('@cyberforge/shared-types').LabSummary) => void;
}) {
  return (
    <Card className="group relative flex flex-col transition-colors hover:border-strong">
      <div className="flex-1 p-5">
        <div className="mb-3 flex items-start justify-between gap-3">
          <div className="min-w-0">
            <Link
              to={`/labs/${lab.id}`}
              className="block truncate text-sm font-semibold transition-colors hover:text-accent"
            >
              {lab.name}
            </Link>
            <p className="mt-0.5 truncate font-mono text-[0.6875rem] text-faint">{lab.slug}</p>
          </div>
          <button
            type="button"
            onClick={() => onToggleFavorite(lab)}
            aria-label={lab.is_favorite ? 'Remove from favourites' : 'Add to favourites'}
            aria-pressed={lab.is_favorite}
            className="-m-1 shrink-0 rounded p-1 transition-colors"
          >
            <Star
              className={cn(
                'h-4 w-4 transition-colors',
                lab.is_favorite ? 'fill-warning text-warning' : 'text-faint hover:text-muted',
              )}
              aria-hidden
            />
          </button>
        </div>

        {lab.description && <p className="cf-truncate-2 text-xs text-muted">{lab.description}</p>}

        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <LabStatusBadge status={lab.status} />
          {lab.status === 'archived' && onUnarchive && (
            <button
              type="button"
              className="text-xs text-accent underline-offset-2 hover:underline"
              onClick={(event) => {
                event.preventDefault();
                onUnarchive(lab);
              }}
            >
              Restore
            </button>
          )}
          <Badge tone="neutral">{humanize(lab.category)}</Badge>
          <Badge tone="neutral">{humanize(lab.difficulty)}</Badge>
          {lab.visibility !== 'private' && <Badge tone="info">{humanize(lab.visibility)}</Badge>}
        </div>

        {lab.tags.length > 0 && (
          <div className="mt-2.5 flex flex-wrap gap-1">
            {lab.tags.slice(0, 4).map((tag) => (
              <span key={tag} className="rounded bg-surface-raised px-1.5 py-0.5 text-[0.625rem] text-faint">
                #{tag}
              </span>
            ))}
            {lab.tags.length > 4 && (
              <span className="px-1 text-[0.625rem] text-faint">+{lab.tags.length - 4}</span>
            )}
          </div>
        )}
      </div>

      <div className="flex items-center justify-between border-t border-subtle px-5 py-2.5 text-[0.6875rem] text-faint">
        <span>
          {lab.service_count} service{lab.service_count === 1 ? '' : 's'}
        </span>
        <span>{formatRelativeTime(lab.updated_at)}</span>
      </div>
    </Card>
  );
}

export default function LabsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { can } = usePermission();
  // Un-archiving is a lifecycle action, not the soft-delete `restore` endpoint.
  // This used to call `/labs/{id}/restore`, which un-deletes a lab — and a
  // soft-deleted lab never appears in this list, so the control could only ever
  // fire the one call that could not help.
  const labAction = useLabActionAnywhere();
  const [createOpen, setCreateOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [search, setSearch] = useState(searchParams.get('q') ?? '');
  const toggleFavorite = useToggleFavorite();

  const filters: LabFilters = useMemo(() => {
    const status = searchParams.getAll('status');
    const category = searchParams.getAll('category');
    return {
      page: Number(searchParams.get('page') ?? 1),
      page_size: 24,
      sort: searchParams.get('sort') ?? '-updated_at',
      ...(searchParams.get('q') ? { q: searchParams.get('q') as string } : {}),
      ...(status.length ? { status } : {}),
      ...(category.length ? { category } : {}),
      ...(searchParams.get('favorites') === '1' ? { favorites_only: true } : {}),
      // Archived labs are hidden unless explicitly asked for; showing them is
      // what makes the restore action reachable.
      ...(status.includes('archived') ? { include_archived: true } : {}),
    };
  }, [searchParams]);

  const { data, isLoading, isError, refetch } = useLabs(filters);

  const setParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(searchParams);
    if (value === null || value === '') next.delete(key);
    else next.set(key, value);
    next.delete('page'); // any filter change resets to the first page
    setSearchParams(next);
  };

  const onSearch = (event: FormEvent) => {
    event.preventDefault();
    setParam('q', search.trim() || null);
  };

  const favoritesOnly = searchParams.get('favorites') === '1';

  return (
    <div>
      <PageHeader
        title="Labs"
        description="Create, configure and operate isolated cybersecurity laboratory environments."
        actions={
          <>
            {can('lab:import') && (
              <Button variant="ghost" size="sm" leftIcon={<Upload className="h-4 w-4" />} onClick={() => setImportOpen(true)}>
                Import
              </Button>
            )}
            <Link to="/templates">
              <Button variant="secondary" size="sm" leftIcon={<Boxes className="h-4 w-4" />}>
                From template
              </Button>
            </Link>
            {can('lab:create') && (
              <Button variant="primary" size="sm" leftIcon={<Plus className="h-4 w-4" />} onClick={() => setCreateOpen(true)}>
                New lab
              </Button>
            )}
          </>
        }
      />

      {/* Filters */}
      <div className="mb-5 flex flex-wrap items-end gap-2">
        <form onSubmit={onSearch} className="min-w-52 flex-1">
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search labs by name, slug or description…"
            leftIcon={<Search className="h-4 w-4" />}
            aria-label="Search labs"
          />
        </form>

        <Select
          value={searchParams.get('status') ?? ''}
          onChange={(event) => setParam('status', event.target.value || null)}
          aria-label="Filter by status"
          className="w-auto min-w-36"
        >
          <option value="">All statuses</option>
          {STATUSES.map((status) => (
            <option key={status} value={status}>
              {humanize(status)}
            </option>
          ))}
        </Select>

        <Select
          value={searchParams.get('category') ?? ''}
          onChange={(event) => setParam('category', event.target.value || null)}
          aria-label="Filter by category"
          className="w-auto min-w-36"
        >
          <option value="">All categories</option>
          {LAB_CATEGORIES.map((category) => (
            <option key={category} value={category}>
              {humanize(category)}
            </option>
          ))}
        </Select>

        <Button
          variant={favoritesOnly ? 'primary' : 'secondary'}
          size="md"
          leftIcon={<Star className={cn('h-4 w-4', favoritesOnly && 'fill-current')} />}
          onClick={() => setParam('favorites', favoritesOnly ? null : '1')}
          aria-pressed={favoritesOnly}
        >
          Favourites
        </Button>
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-hidden>
          {Array.from({ length: 6 }, (_, index) => (
            <Card key={index} className="p-5">
              <Skeleton className="mb-3 h-4 w-2/3" />
              <Skeleton className="mb-2 h-3 w-full" />
              <Skeleton className="h-3 w-4/5" />
            </Card>
          ))}
        </div>
      ) : isError ? (
        <ErrorState title="Could not load labs" onRetry={() => void refetch()} />
      ) : !data?.items.length ? (
        <Card>
          <EmptyState
            icon={<FlaskConical className="h-6 w-6" />}
            title={filters.q || favoritesOnly ? 'No labs match your filters' : 'No labs yet'}
            description={
              filters.q || favoritesOnly
                ? 'Try a different search term, or clear the filters.'
                : 'Create your first lab from scratch, or start from one of the built-in templates.'
            }
            action={
              can('lab:create') ? (
                <div className="flex gap-2">
                  <Button variant="primary" leftIcon={<Plus className="h-4 w-4" />} onClick={() => setCreateOpen(true)}>
                    New lab
                  </Button>
                  <Link to="/templates">
                    <Button variant="secondary">Browse templates</Button>
                  </Link>
                </div>
              ) : undefined
            }
          />
        </Card>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {data.items.map((lab) => (
              <LabCard
                key={lab.id}
                lab={lab}
                onToggleFavorite={(target) =>
                  toggleFavorite.mutate({ labId: target.id, favorite: !target.is_favorite })
                }
                onUnarchive={
                  can('lab:control')
                    ? (target) => labAction.mutate({ labId: target.id, action: 'unarchive' })
                    : undefined
                }
              />
            ))}
          </div>

          {data.meta.pages > 1 && (
            <div className="mt-6 flex items-center justify-between">
              <p className="text-xs text-faint">
                Page {data.meta.page} of {data.meta.pages} · {data.meta.total} labs
              </p>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!data.meta.has_previous}
                  onClick={() => setSearchParams((p) => {
                    const next = new URLSearchParams(p);
                    next.set('page', String(data.meta.page - 1));
                    return next;
                  })}
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!data.meta.has_next}
                  onClick={() => setSearchParams((p) => {
                    const next = new URLSearchParams(p);
                    next.set('page', String(data.meta.page + 1));
                    return next;
                  })}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </>
      )}

      <CreateLabModal open={createOpen} onClose={() => setCreateOpen(false)} />
      <ImportLabModal open={importOpen} onClose={() => setImportOpen(false)} />
    </div>
  );
}
