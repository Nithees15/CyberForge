// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Choose an image by searching, instead of typing a reference from memory.
 *
 * A free-text image field puts the whole burden on the author: know the exact
 * repository, know which tags exist, and discover a typo later as a failed pull
 * at lab start. This searches the registry and lists real tags.
 *
 * Falls back to plain text input whenever search is unavailable — offline, or
 * `CYBERFORGE_REGISTRY_SEARCH_ENABLED=false`. The field must keep working on a
 * disconnected machine, which is a normal way to run this platform.
 */

import { useEffect, useState } from 'react';
import { Search, Star } from 'lucide-react';

import type { RegistrySearchResult, RegistryTag } from '@cyberforge/shared-types';

import { Badge, Button, Input } from '@/components/ui';
import { useImageSearch, useImageTags } from '@/hooks/use-control';
import { useDebounced } from '@/lib/utils';

export function ImagePicker({
  value,
  onChange,
  label = 'Image',
  hint,
  error,
}: {
  value: string;
  onChange: (reference: string) => void;
  label?: string;
  hint?: string;
  error?: string;
}) {
  const [query, setQuery] = useState('');
  const [repository, setRepository] = useState<string | null>(null);
  const debounced = useDebounced(query, 350);

  const search = useImageSearch(debounced);
  const tags = useImageTags(repository);

  // A picked repository is only half an answer; clear it when the search
  // changes so the tag list never belongs to a different image.
  useEffect(() => setRepository(null), [debounced]);

  const unavailable = search.data && search.data.reachable === false;

  return (
    <div className="space-y-2">
      <Input
        label={label}
        hint={hint}
        error={error}
        className="font-mono text-xs"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder="busybox:1.37"
      />

      <div className="rounded-lg border border-subtle p-3">
        <Input
          aria-label="Search the registry"
          leftIcon={<Search className="h-3.5 w-3.5" />}
          className="text-xs"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search Docker Hub — nginx, postgres, kali…"
        />

        {unavailable && (
          <p className="mt-2 text-xs text-faint">
            The registry could not be reached, so search is unavailable. Type a reference above —
            it still works, and the image is pulled when the lab starts.
          </p>
        )}

        {!unavailable && search.isFetching && (
          <p className="mt-2 text-xs text-faint">Searching…</p>
        )}

        {!unavailable && !search.isFetching && debounced && !search.data?.results.length && (
          <p className="mt-2 text-xs text-faint">Nothing matched “{debounced}”.</p>
        )}

        {!repository && !!search.data?.results.length && (
          <ul className="mt-2 max-h-48 space-y-1 overflow-y-auto">
            {search.data.results.map((result: RegistrySearchResult) => (
              <li key={result.name}>
                <button
                  type="button"
                  onClick={() => setRepository(result.name)}
                  className="flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-accent"
                >
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <code className="truncate font-mono text-xs">{result.name}</code>
                      {result.official && <Badge tone="accent">official</Badge>}
                    </span>
                    {result.description && (
                      <span className="mt-0.5 block truncate text-[0.6875rem] text-faint">
                        {result.description}
                      </span>
                    )}
                  </span>
                  <span className="flex shrink-0 items-center gap-1 text-[0.625rem] text-faint">
                    <Star className="h-3 w-3" aria-hidden />
                    {result.stars}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}

        {repository && (
          <div className="mt-2">
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <p className="truncate text-xs">
                Tags for <code className="font-mono">{repository}</code>
              </p>
              <Button size="sm" variant="ghost" onClick={() => setRepository(null)}>
                Back
              </Button>
            </div>
            {tags.isFetching ? (
              <p className="text-xs text-faint">Loading tags…</p>
            ) : !tags.data?.tags.length ? (
              <p className="text-xs text-faint">No tags found.</p>
            ) : (
              <div className="flex max-h-40 flex-wrap gap-1 overflow-y-auto">
                {tags.data.tags.map((tag: RegistryTag) => (
                  <button
                    key={tag.name}
                    type="button"
                    onClick={() => {
                      onChange(`${repository}:${tag.name}`);
                      setRepository(null);
                      setQuery('');
                    }}
                    className="rounded-md border border-subtle px-2 py-1 font-mono text-[0.6875rem] transition-colors hover:border-accent/40 hover:text-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                  >
                    {tag.name}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
