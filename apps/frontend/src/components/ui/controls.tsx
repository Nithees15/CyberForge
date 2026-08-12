// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Composite controls built on the base kit.
 *
 * These exist because the same shapes recur across the control surfaces — a
 * tabbed detail page, an editable list of strings, a key/value map, a scrolling
 * log pane. Defining them once keeps behaviour (keyboard handling, empty
 * states, autoscroll) identical everywhere rather than re-invented per page.
 */

import {
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react';
import { ChevronDown, Plus, X } from 'lucide-react';

import { Button, Input } from '@/components/ui';
import { useDialogBehaviour } from '@/hooks/use-dialog';
import { cn } from '@/lib/utils';

// ================================================================== Tabs

export interface TabDefinition {
  id: string;
  label: string;
  icon?: ReactNode;
  /** Rendered next to the label — a count, a status dot. */
  badge?: ReactNode;
  content: ReactNode;
}

/**
 * Tabs with roving focus.
 *
 * Arrow keys move between tabs and Home/End jump to the ends, which is what
 * the WAI-ARIA tabs pattern requires; without it a keyboard user has to tab
 * through every panel to reach the last one.
 */
export function Tabs({
  tabs,
  active,
  onChange,
  className,
}: {
  tabs: TabDefinition[];
  active: string;
  onChange: (id: string) => void;
  className?: string;
}) {
  const baseId = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const current = tabs.find((tab) => tab.id === active) ?? tabs[0];

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = tabs.findIndex((tab) => tab.id === active);
    let next = index;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabs.length - 1;
    else return;

    const target = tabs[next];
    if (!target) return;
    event.preventDefault();
    onChange(target.id);
    // On one expression deliberately: split across lines, the leading `[next]`
    // reads as an array literal starting a new statement, which is exactly the
    // automatic-semicolon-insertion hazard `no-unexpected-multiline` exists for.
    const buttons = listRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
    buttons?.[next]?.focus();
  };

  return (
    <div className={className}>
      <div
        ref={listRef}
        role="tablist"
        onKeyDown={onKeyDown}
        className="flex gap-1 overflow-x-auto border-b border-subtle"
      >
        {tabs.map((tab) => {
          const selected = tab.id === current?.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              id={`${baseId}-tab-${tab.id}`}
              aria-selected={selected}
              aria-controls={`${baseId}-panel-${tab.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => onChange(tab.id)}
              className={cn(
                'flex shrink-0 items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium transition-colors',
                'focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-accent',
                selected
                  ? 'border-accent text-content'
                  : 'border-transparent text-muted hover:text-content',
              )}
            >
              {tab.icon}
              {tab.label}
              {tab.badge}
            </button>
          );
        })}
      </div>

      {current && (
        <div
          role="tabpanel"
          id={`${baseId}-panel-${current.id}`}
          aria-labelledby={`${baseId}-tab-${current.id}`}
          tabIndex={0}
          className="pt-5 focus-visible:outline-none"
        >
          {current.content}
        </div>
      )}
    </div>
  );
}

/**
 * The tab bar on its own, for pages that render their panels themselves.
 *
 * `Tabs` above owns both the bar and the panel content, which does not suit a
 * page whose sections are long and conditionally rendered. Those pages
 * hand-rolled a `role="tablist"` with nothing else the pattern requires: no
 * roving `tabIndex` (so every tab was a separate tab stop), no arrow-key
 * movement, and no `aria-controls` tying a tab to its panel. Sharing the bar
 * keeps one correct implementation instead of three partial ones.
 *
 * Pair with `TabPanel`, using the same `idBase`.
 */
export function TabBar<T extends string>({
  tabs,
  active,
  onChange,
  idBase,
  className,
}: {
  tabs: { id: T; label: string; badge?: ReactNode }[];
  active: T;
  onChange: (id: T) => void;
  idBase: string;
  className?: string;
}) {
  const listRef = useRef<HTMLDivElement>(null);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = tabs.findIndex((tab) => tab.id === active);
    let next = index;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabs.length - 1;
    else return;

    const target = tabs[next];
    if (!target) return;
    event.preventDefault();
    onChange(target.id);
    listRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  };

  return (
    <div
      ref={listRef}
      role="tablist"
      onKeyDown={onKeyDown}
      className={cn('flex gap-1 border-b border-subtle', className)}
    >
      {tabs.map((tab) => {
        const selected = tab.id === active;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={`${idBase}-tab-${tab.id}`}
            aria-selected={selected}
            aria-controls={`${idBase}-panel-${tab.id}`}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(tab.id)}
            className={cn(
              '-mb-px border-b-2 px-3 py-2 text-xs font-medium transition-colors',
              'focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-accent',
              selected
                ? 'border-accent text-accent'
                : 'border-transparent text-muted hover:text-content',
            )}
          >
            {tab.label}
            {tab.badge !== undefined && <span className="ml-1.5 text-faint">{tab.badge}</span>}
          </button>
        );
      })}
    </div>
  );
}

/** The panel half of {@link TabBar}. */
export function TabPanel({
  id,
  idBase,
  children,
  className,
}: {
  id: string;
  idBase: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role="tabpanel"
      id={`${idBase}-panel-${id}`}
      aria-labelledby={`${idBase}-tab-${id}`}
      tabIndex={0}
      className={cn('focus-visible:outline-none', className)}
    >
      {children}
    </div>
  );
}

/**
 * Says so when a list is showing only part of what exists.
 *
 * Several pages fetch a fixed `page_size` and render the result with no
 * indication that anything was left out — one even printed the *total* as a tab
 * badge next to a list capped at fifty. Silent truncation reads as "this is
 * everything", which is the one thing it is not.
 *
 * Deliberately not a pager: these pages have no page state, and inventing one
 * for each is a bigger change than telling the truth about the cap.
 */
export function TruncationNotice({
  shown,
  total,
  noun,
}: {
  shown: number;
  total: number | undefined;
  noun: string;
}) {
  if (total === undefined || total <= shown) return null;
  return (
    <p className="px-4 py-2.5 text-xs text-faint" role="status">
      Showing the first {shown} of {total} {noun}. Narrow the filters to find a specific one.
    </p>
  );
}

// ================================================================ Drawer

/**
 * Right-hand side panel.
 *
 * Used instead of a modal when the thing behind stays relevant — editing one
 * service while the rest of the lab is still on screen, for example.
 */
export function Drawer({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  width = 'md',
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children: ReactNode;
  footer?: ReactNode;
  width?: 'md' | 'lg' | 'xl';
}) {
  const titleId = useId();
  const descriptionId = useId();
  const panelRef = useRef<HTMLDivElement>(null);

  // Shared with `Modal`: escape, scroll lock, initial focus, focus restore and
  // a trap. Previously the drawer had no trap and no focus management at all,
  // so Tab walked straight out into the page behind it.
  useDialogBehaviour(open, onClose, panelRef);

  if (!open) return null;

  const widths = { md: 'max-w-lg', lg: 'max-w-2xl', xl: 'max-w-4xl' };

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      {/*
        A div, not a button. As a full-viewport `<button aria-label="Close">`
        this took focus *before* the dialog and was announced as "Close,
        button" — the first thing a screen-reader user met. Click-to-dismiss is
        a pointer affordance; Escape and the explicit close button are the
        accessible paths, and both exist.
      */}
      <div
        aria-hidden
        className="absolute inset-0 bg-black/60 backdrop-blur-sm"
        onClick={onClose}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        {...(description ? { 'aria-describedby': descriptionId } : {})}
        tabIndex={-1}
        className={cn(
          'relative flex h-full w-full flex-col border-l border-subtle bg-surface shadow-2xl',
          widths[width],
        )}
      >
        <div className="flex items-start justify-between gap-4 border-b border-subtle px-5 py-4">
          <div className="min-w-0">
            <h2 id={titleId} className="truncate text-base font-semibold">
              {title}
            </h2>
            {description && (
              <p id={descriptionId} className="mt-1 text-sm text-muted">
                {description}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close panel"
            className="shrink-0 rounded-lg p-1 text-faint transition-colors hover:bg-surface-raised hover:text-content"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-5">{children}</div>

        {footer && (
          <div className="flex justify-end gap-2 border-t border-subtle px-5 py-4">{footer}</div>
        )}
      </div>
    </div>
  );
}

// ============================================================ ListEditor

/**
 * Editable list of strings.
 *
 * Enter adds, so the common case (typing several entries in a row) needs no
 * mouse. Duplicates are rejected silently rather than with an error, because
 * re-typing an existing entry is a slip, not a mistake worth interrupting for.
 */
export function ListEditor({
  label,
  hint,
  value,
  onChange,
  placeholder,
  mono = true,
  disabled = false,
}: {
  label: string;
  hint?: string;
  value: string[];
  onChange: (next: string[]) => void;
  placeholder?: string;
  mono?: boolean;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState('');

  const add = () => {
    const entry = draft.trim();
    if (!entry) return;
    if (!value.includes(entry)) onChange([...value, entry]);
    setDraft('');
  };

  return (
    <div>
      <p className="mb-1.5 text-xs font-medium text-muted">{label}</p>
      {hint && <p className="mb-2 text-xs text-faint">{hint}</p>}

      {value.length > 0 && (
        <ul className="mb-2 flex flex-wrap gap-1.5">
          {value.map((entry) => (
            <li
              key={entry}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-md border border-subtle bg-surface-hover py-1 pl-2.5 pr-1 text-xs',
                mono && 'font-mono',
              )}
            >
              {entry}
              {!disabled && (
                <button
                  type="button"
                  aria-label={`Remove ${entry}`}
                  onClick={() => onChange(value.filter((item) => item !== entry))}
                  className="rounded p-0.5 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {!disabled && (
        <div className="flex gap-2">
          <Input
            aria-label={label}
            className={cn('flex-1', mono && 'font-mono text-xs')}
            placeholder={placeholder}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault();
                add();
              }
            }}
          />
          <Button type="button" size="sm" onClick={add} leftIcon={<Plus className="h-3.5 w-3.5" />}>
            Add
          </Button>
        </div>
      )}
    </div>
  );
}

// ======================================================== KeyValueEditor

/** Editable string map — environment variables, labels, headers. */
export function KeyValueEditor({
  label,
  hint,
  value,
  onChange,
  keyPlaceholder = 'KEY',
  valuePlaceholder = 'value',
  secretValues = false,
}: {
  label: string;
  hint?: string;
  value: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
  keyPlaceholder?: string;
  valuePlaceholder?: string;
  /** Masks values in the UI. The data still round-trips in the clear. */
  secretValues?: boolean;
}) {
  const [draftKey, setDraftKey] = useState('');
  const [draftValue, setDraftValue] = useState('');

  const entries = Object.entries(value);

  const add = () => {
    const key = draftKey.trim();
    if (!key) return;
    onChange({ ...value, [key]: draftValue });
    setDraftKey('');
    setDraftValue('');
  };

  return (
    <div>
      <p className="mb-1.5 text-xs font-medium text-muted">{label}</p>
      {hint && <p className="mb-2 text-xs text-faint">{hint}</p>}

      {entries.length > 0 && (
        <div className="mb-2 space-y-1.5">
          {entries.map(([key, entryValue]) => (
            <div key={key} className="flex items-center gap-2">
              <code className="w-2/5 shrink-0 truncate rounded-md border border-subtle bg-surface-hover px-2 py-1.5 font-mono text-xs">
                {key}
              </code>
              <Input
                aria-label={`Value for ${key}`}
                className="flex-1 font-mono text-xs"
                type={secretValues ? 'password' : 'text'}
                value={entryValue}
                onChange={(event) => onChange({ ...value, [key]: event.target.value })}
              />
              <button
                type="button"
                aria-label={`Remove ${key}`}
                onClick={() => {
                  const next = { ...value };
                  delete next[key];
                  onChange(next);
                }}
                className="rounded p-1 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="flex gap-2">
        <Input
          aria-label={`${label} name`}
          className="w-2/5 font-mono text-xs"
          placeholder={keyPlaceholder}
          value={draftKey}
          onChange={(event) => setDraftKey(event.target.value)}
        />
        <Input
          aria-label={`${label} value`}
          className="flex-1 font-mono text-xs"
          placeholder={valuePlaceholder}
          value={draftValue}
          onChange={(event) => setDraftValue(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              add();
            }
          }}
        />
        <Button type="button" size="sm" onClick={add} leftIcon={<Plus className="h-3.5 w-3.5" />}>
          Add
        </Button>
      </div>
    </div>
  );
}

// ============================================================= LogViewer

/**
 * Scrolling log pane with follow-tail.
 *
 * Follow disengages the moment the user scrolls up — yanking someone back to
 * the bottom while they are reading is the single most irritating thing a log
 * viewer can do — and re-engages when they scroll back down.
 */
export function LogViewer({
  lines,
  follow,
  onFollowChange,
  filter = '',
  emptyMessage = 'No output.',
  className,
}: {
  lines: string[];
  follow: boolean;
  onFollowChange: (follow: boolean) => void;
  filter?: string;
  emptyMessage?: string;
  className?: string;
}) {
  const containerRef = useRef<HTMLDivElement>(null);

  const visible = filter
    ? lines.filter((line) => line.toLowerCase().includes(filter.toLowerCase()))
    : lines;

  useEffect(() => {
    if (!follow) return;
    const node = containerRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [visible.length, follow]);

  const onScroll = useCallback(() => {
    const node = containerRef.current;
    if (!node) return;
    const atBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 24;
    if (atBottom !== follow) onFollowChange(atBottom);
  }, [follow, onFollowChange]);

  return (
    <div
      ref={containerRef}
      onScroll={onScroll}
      className={cn(
        'h-96 overflow-auto rounded-lg border border-subtle bg-black/40 p-3 font-mono text-xs leading-relaxed',
        className,
      )}
    >
      {visible.length === 0 ? (
        <p className="text-faint">{filter ? `No lines match "${filter}".` : emptyMessage}</p>
      ) : (
        visible.map((line, index) => (
          <div key={`${index}-${line.slice(0, 24)}`} className="whitespace-pre-wrap break-all">
            {line}
          </div>
        ))
      )}
    </div>
  );
}

// ============================================================= Sparkline

/**
 * Inline trend line.
 *
 * SVG rather than a charting library: one path element costs nothing, and
 * pulling in a chart dependency for this would be the largest thing in the
 * bundle.
 */
export function Sparkline({
  values,
  max,
  label,
  className,
}: {
  values: number[];
  /** Fixed ceiling. Omit to scale to the data, which exaggerates small moves. */
  max?: number;
  label: string;
  className?: string;
}) {
  if (values.length < 2) return null;

  const ceiling = max ?? Math.max(...values, 1);
  const points = values
    .map((value, index) => {
      const x = (index / (values.length - 1)) * 100;
      const y = 100 - Math.min(value / ceiling, 1) * 100;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(' ');

  return (
    <svg
      viewBox="0 0 100 100"
      preserveAspectRatio="none"
      role="img"
      aria-label={`${label}: ${(values.at(-1) ?? 0).toFixed(1)}, ${values.length} samples`}
      className={cn('h-10 w-full', className)}
    >
      <polyline
        points={points}
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

// ============================================================== Collapse

export function Collapse({
  title,
  children,
  defaultOpen = false,
}: {
  title: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="rounded-lg border border-subtle">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm font-medium"
      >
        {title}
        <ChevronDown
          className={cn('h-4 w-4 shrink-0 text-faint transition-transform', open && 'rotate-180')}
          aria-hidden
        />
      </button>
      {open && <div className="border-t border-subtle px-3 py-3">{children}</div>}
    </div>
  );
}
