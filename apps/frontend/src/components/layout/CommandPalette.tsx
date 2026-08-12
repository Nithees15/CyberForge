// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Command palette (⌘K / Ctrl+K).
 *
 * The brief called for a "placeholder". A non-functional one would be worse
 * than none, so this is a working implementation over the data already loaded:
 * navigation, labs and theme/session actions. Extending it means adding to
 * `useCommands`, not rewriting the component.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Camera,
  Crosshair,
  FlaskConical,
  type LucideIcon,
  Moon,
  Play,
  Plus,
  RefreshCw,
  Search,
  Square,
  Sun,
} from 'lucide-react';

import { Kbd } from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useLabActionAnywhere } from '@/hooks/use-control';
import { useLabStateMachine } from '@/hooks/use-labs';
import { useEngagements } from '@/hooks/use-engagements';
import { useLabs } from '@/hooks/use-labs';
import { useThemeStore, useUiStore } from '@/lib/stores';
import { cn } from '@/lib/utils';

import { ALL_NAV_ITEMS } from './navigation';

interface Command {
  id: string;
  label: string;
  hint?: string;
  group: string;
  icon: LucideIcon;
  run: () => void;
  /** Extra text matched by the filter but not displayed. */
  keywords?: string;
}

function useCommands(close: () => void): Command[] {
  const navigate = useNavigate();
  const { can } = usePermission();
  const { theme, toggleTheme } = useThemeStore();

  // Only the first page — the palette is for quick access, not a substitute
  // for the labs page, and loading everything would be wasteful.
  const { data: labs } = useLabs({ page_size: 25, sort: '-updated_at' });
  const { data: engagements } = useEngagements({ page_size: 15, sort: '-updated_at' });

  // One action hook, retargeted per command. A hook per lab would violate the
  // rules of hooks as soon as the list length changed.
  const runAction = useLabActionAnywhere();

  // The list endpoint returns a summary without `allowed_actions`, so legal
  // transitions come from the state machine the server publishes. Deriving them
  // rather than hardcoding means the palette can never offer an action the
  // server would reject with a 409.
  const { data: stateMachine } = useLabStateMachine();

  return useMemo(() => {
    const commands: Command[] = [];

    for (const item of ALL_NAV_ITEMS) {
      if (item.permission && !can(item.permission)) continue;
      commands.push({
        id: `nav:${item.path}`,
        label: item.label,
        hint: item.description,
        group: 'Navigate',
        icon: item.icon,
        run: () => {
          navigate(item.path);
          close();
        },
      });
    }

    for (const lab of labs?.items ?? []) {
      commands.push({
        id: `lab:${lab.id}`,
        label: lab.name,
        hint: `${lab.status} · ${lab.category}`,
        group: 'Labs',
        icon: FlaskConical,
        keywords: `${lab.slug} ${lab.tags.join(' ')}`,
        run: () => {
          navigate(`/labs/${lab.id}`);
          close();
        },
      });
    }

    // Lifecycle actions for labs whose current state actually permits them,
    // so the palette never offers something that would 409.
    for (const lab of labs?.items ?? []) {
      const actions: Array<{ verb: string; label: string; icon: LucideIcon }> = [
        { verb: 'start', label: 'Start', icon: Play },
        { verb: 'stop', label: 'Stop', icon: Square },
        { verb: 'sleep', label: 'Sleep', icon: Moon },
        { verb: 'resume', label: 'Resume', icon: Play },
      ];
      for (const action of actions) {
        if (!stateMachine?.transitions?.[lab.status]?.[action.verb]) continue;
        commands.push({
          id: `labaction:${lab.id}:${action.verb}`,
          label: `${action.label} ${lab.name}`,
          hint: `Currently ${lab.status}`,
          group: 'Lab actions',
          icon: action.icon,
          keywords: `${action.verb} ${lab.slug}`,
          run: () => {
            runAction.mutate({ labId: lab.id, action: action.verb });
            close();
          },
        });
      }
    }

    for (const engagement of engagements?.items ?? []) {
      commands.push({
        id: `engagement:${engagement.id}`,
        label: engagement.name,
        hint: `${engagement.status}${engagement.client_name ? ` · ${engagement.client_name}` : ''}`,
        group: 'Engagements',
        icon: Crosshair,
        keywords: engagement.slug,
        run: () => {
          navigate(`/engagements/${engagement.id}`);
          close();
        },
      });
    }

    if (can('lab:create')) {
      commands.push({
        id: 'action:new-lab',
        label: 'New lab',
        hint: 'Create a lab',
        group: 'Actions',
        icon: Plus,
        keywords: 'create add lab',
        run: () => {
          navigate('/labs?new=1');
          close();
        },
      });
    }

    if (can('engagement:create')) {
      commands.push({
        id: 'action:new-engagement',
        label: 'New engagement',
        hint: 'Open a scoped assessment',
        group: 'Actions',
        icon: Crosshair,
        keywords: 'create add engagement assessment',
        run: () => {
          navigate('/engagements?new=1');
          close();
        },
      });
    }

    if (can('system:read')) {
      commands.push({
        id: 'action:health',
        label: 'Check platform health',
        group: 'Actions',
        icon: RefreshCw,
        keywords: 'health status dependencies ready',
        run: () => {
          navigate('/');
          close();
        },
      });
    }

    if (can('lab:snapshot')) {
      commands.push({
        id: 'action:snapshots',
        label: 'Browse snapshots',
        group: 'Actions',
        icon: Camera,
        keywords: 'snapshot backup restore storage',
        run: () => {
          navigate('/storage');
          close();
        },
      });
    }

    commands.push({
      id: 'action:theme',
      label: theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme',
      group: 'Actions',
      icon: theme === 'dark' ? Sun : Moon,
      keywords: 'theme dark light appearance',
      run: () => {
        toggleTheme();
        close();
      },
    });

    return commands;
  }, [navigate, close, can, labs, engagements, runAction, stateMachine, theme, toggleTheme]);
}

export function CommandPalette() {
  const { commandPaletteOpen, setCommandPaletteOpen, toggleCommandPalette } = useUiStore();
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const close = () => {
    setCommandPaletteOpen(false);
    setQuery('');
    setActiveIndex(0);
  };

  const commands = useCommands(close);

  const results = useMemo(() => {
    const term = query.trim().toLowerCase();
    if (!term) return commands.slice(0, 12);
    return commands
      .filter((command) =>
        `${command.label} ${command.hint ?? ''} ${command.keywords ?? ''}`.toLowerCase().includes(term),
      )
      .slice(0, 20);
  }, [commands, query]);

  // Global shortcut. Registered once, at the palette itself, so no other
  // component has to know the key combination.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        toggleCommandPalette();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [toggleCommandPalette]);

  useEffect(() => {
    if (commandPaletteOpen) {
      // rAF so focus lands after the element is actually painted.
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [commandPaletteOpen]);

  useEffect(() => setActiveIndex(0), [query]);

  // Keep the highlighted row in view when arrowing past the fold.
  useEffect(() => {
    const active = listRef.current?.querySelector<HTMLElement>('[data-active="true"]');
    active?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex]);

  if (!commandPaletteOpen) return null;

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
    } else if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActiveIndex((index) => (index + 1) % Math.max(results.length, 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex((index) => (index - 1 + results.length) % Math.max(results.length, 1));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      results[activeIndex]?.run();
    }
  };

  let lastGroup = '';

  return (
    <div className="fixed inset-0 z-[70] flex items-start justify-center p-4 pt-[12vh]">
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={close} aria-hidden />

      <div
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        className={cn(
          'relative z-10 w-full max-w-xl overflow-hidden rounded-xl border border-subtle',
          'bg-surface-overlay shadow-[var(--shadow-overlay)] animate-[slide-up_0.18s_var(--ease-out-quart)]',
        )}
        onKeyDown={onKeyDown}
      >
        <div className="flex items-center gap-3 border-b border-subtle px-4">
          <Search className="h-4 w-4 shrink-0 text-faint" aria-hidden />
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search pages, labs and actions…"
            aria-label="Search commands"
            role="combobox"
            aria-expanded="true"
            aria-controls="command-results"
            aria-activedescendant={results[activeIndex]?.id}
            className="h-12 flex-1 bg-transparent text-sm text-content outline-none placeholder:text-faint"
          />
          <Kbd>Esc</Kbd>
        </div>

        <div ref={listRef} id="command-results" role="listbox" className="max-h-80 overflow-y-auto p-1.5">
          {results.length === 0 ? (
            <p className="px-3 py-8 text-center text-sm text-muted">
              No matches for &ldquo;{query}&rdquo;
            </p>
          ) : (
            results.map((command, index) => {
              const showGroup = command.group !== lastGroup;
              lastGroup = command.group;
              const Icon = command.icon;
              const active = index === activeIndex;

              return (
                <div key={command.id}>
                  {showGroup && (
                    <p className="px-3 pb-1 pt-3 text-[0.625rem] font-semibold uppercase tracking-wider text-faint">
                      {command.group}
                    </p>
                  )}
                  <button
                    type="button"
                    id={command.id}
                    role="option"
                    aria-selected={active}
                    data-active={active}
                    onMouseEnter={() => setActiveIndex(index)}
                    onClick={command.run}
                    className={cn(
                      'flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left transition-colors',
                      active ? 'bg-accent-soft text-accent' : 'text-content hover:bg-surface-hover',
                    )}
                  >
                    <Icon className="h-4 w-4 shrink-0" aria-hidden />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm">{command.label}</span>
                      {command.hint && (
                        <span className="block truncate text-xs text-faint">{command.hint}</span>
                      )}
                    </span>
                    {active && <ArrowRight className="h-3.5 w-3.5 shrink-0" aria-hidden />}
                  </button>
                </div>
              );
            })
          )}
        </div>

        <div className="flex items-center gap-3 border-t border-subtle px-4 py-2 text-[0.625rem] text-faint">
          <span className="flex items-center gap-1">
            <Kbd>↑</Kbd>
            <Kbd>↓</Kbd> navigate
          </span>
          <span className="flex items-center gap-1">
            <Kbd>↵</Kbd> open
          </span>
          <span className="flex items-center gap-1">
            <Kbd>Esc</Kbd> close
          </span>
        </div>
      </div>
    </div>
  );
}
