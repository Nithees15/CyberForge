// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * A deliberately small Markdown renderer for lab briefs.
 *
 * **Why not a library.** The repo's rule is to avoid a dependency when a cheap
 * *correct* substitute exists. A full CommonMark implementation is not cheap to
 * hand-roll — but a lab brief is short structured prose, not a document format,
 * and the subset below covers every brief the catalog ships.
 *
 * **Why not `dangerouslySetInnerHTML`.** A brief can arrive from an imported
 * `.cyberforge.json` written by someone else. Every node here is a React
 * element built from escaped text, so there is no HTML sink to inject into:
 * `<img onerror=...>` in a brief renders as those literal characters. Link
 * targets are additionally scheme-checked, since `javascript:` in an `href` is
 * script execution that escaping alone does not stop.
 *
 * Supported: ATX headings, paragraphs, unordered and ordered lists, fenced code
 * blocks, blockquotes, horizontal rules, and inline `code`, **bold**, *italic*
 * and [links](https://example.com). Anything else renders as its literal text,
 * which is the honest failure mode — visible, never silently dropped.
 */

import { Fragment, type ReactNode } from 'react';

import { cn } from '@/lib/utils';

/** Only these schemes may appear in a rendered link. */
const SAFE_SCHEME = /^(https?:|mailto:|#|\/)/i;

function safeHref(href: string): string | null {
  const trimmed = href.trim();
  return SAFE_SCHEME.test(trimmed) ? trimmed : null;
}

/**
 * Inline spans: code, bold, italic, links.
 *
 * One pass with an alternation, so a `**bold**` inside a code span is not
 * re-parsed — code wins, which is what a reader typing `**` into backticks
 * means. Everything not matched is emitted as plain text and therefore escaped.
 */
const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*]+\*)|(\[[^\]]+\]\([^)\s]+\))/g;

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let index = 0;

  for (const match of text.matchAll(INLINE)) {
    const start = match.index;
    if (start > cursor) nodes.push(text.slice(cursor, start));
    const token = match[0];
    const key = `${keyPrefix}-${index++}`;

    if (token.startsWith('`')) {
      nodes.push(
        <code key={key} className="rounded bg-surface-hover px-1 py-0.5 font-mono text-[0.8125em]">
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith('**')) {
      nodes.push(<strong key={key}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith('*')) {
      nodes.push(<em key={key}>{token.slice(1, -1)}</em>);
    } else {
      const split = token.indexOf('](');
      const label = token.slice(1, split);
      const href = safeHref(token.slice(split + 2, -1));
      nodes.push(
        href ? (
          <a
            key={key}
            href={href}
            target="_blank"
            rel="noreferrer noopener"
            className="text-accent underline underline-offset-2"
          >
            {label}
          </a>
        ) : (
          // Refused rather than rendered inert: a link that silently does
          // nothing reads as a broken page, not as a blocked one.
          <span key={key} title="Link removed: unsupported scheme">
            {label}
          </span>
        ),
      );
    }
    cursor = start + token.length;
  }

  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

type Block =
  | { kind: 'heading'; level: number; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'list'; ordered: boolean; items: string[] }
  | { kind: 'code'; text: string }
  | { kind: 'quote'; text: string }
  | { kind: 'rule' };

const FENCE = /^\s*```/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const RULE = /^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/;
const QUOTE = /^\s*>\s?/;
const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const BLOCK_START = /^(#{1,6}\s|\s*[-*+]\s|\s*\d+[.)]\s|\s*>|\s*```)/;

function parse(source: string): Block[] {
  const lines = source.replace(/\r\n/g, '\n').split('\n');
  const blocks: Block[] = [];
  let index = 0;

  // Past the end reads as blank, which every loop below already treats as a
  // terminator. That keeps the bounds check in one place instead of pairing an
  // `index < lines.length` with a non-null assertion at each access.
  const at = (position: number): string => lines[position] ?? '';

  while (index < lines.length) {
    const line = at(index);

    if (!line.trim()) {
      index += 1;
      continue;
    }

    // Fenced code. An unterminated fence runs to the end of the document
    // rather than swallowing the rest as prose.
    if (FENCE.test(line)) {
      const body: string[] = [];
      index += 1;
      while (index < lines.length && !FENCE.test(at(index))) {
        body.push(at(index));
        index += 1;
      }
      index += 1; // closing fence
      blocks.push({ kind: 'code', text: body.join('\n') });
      continue;
    }

    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({ kind: 'heading', level: (heading[1] ?? '#').length, text: heading[2] ?? '' });
      index += 1;
      continue;
    }

    if (RULE.test(line)) {
      blocks.push({ kind: 'rule' });
      index += 1;
      continue;
    }

    if (QUOTE.test(line)) {
      const body: string[] = [];
      while (index < lines.length && QUOTE.test(at(index))) {
        body.push(at(index).replace(QUOTE, ''));
        index += 1;
      }
      blocks.push({ kind: 'quote', text: body.join(' ') });
      continue;
    }

    if (BULLET.test(line) || NUMBERED.test(line)) {
      const ordered = !BULLET.test(line);
      const pattern = ordered ? NUMBERED : BULLET;
      const items: string[] = [];
      for (let match = pattern.exec(at(index)); match; match = pattern.exec(at(index))) {
        items.push(match[1] ?? '');
        index += 1;
      }
      blocks.push({ kind: 'list', ordered, items });
      continue;
    }

    // Paragraph: consecutive non-blank lines that start no other block.
    const body: string[] = [];
    while (index < lines.length && at(index).trim() && !BLOCK_START.test(at(index))) {
      body.push(at(index).trim());
      index += 1;
    }
    blocks.push({ kind: 'paragraph', text: body.join(' ') });
  }

  return blocks;
}

const HEADING_SIZE = ['text-base', 'text-sm', 'text-sm', 'text-xs', 'text-xs', 'text-xs'];

export interface MarkdownProps {
  children: string;
  className?: string;
}

export function Markdown({ children, className }: MarkdownProps) {
  const blocks = parse(children);

  return (
    <div className={cn('space-y-3 text-sm leading-relaxed text-muted', className)}>
      {blocks.map((block, index) => {
        const key = `b${index}`;
        switch (block.kind) {
          case 'heading': {
            const Tag = `h${Math.min(block.level + 2, 6)}` as 'h3';
            return (
              <Tag
                key={key}
                className={cn(
                  'font-semibold text-content',
                  HEADING_SIZE[block.level - 1] ?? 'text-xs',
                )}
              >
                {renderInline(block.text, key)}
              </Tag>
            );
          }
          case 'code':
            return (
              <pre
                key={key}
                className="overflow-x-auto rounded-lg border border-subtle bg-surface-raised p-3 font-mono text-xs text-content"
              >
                <code>{block.text}</code>
              </pre>
            );
          case 'list': {
            const Tag = block.ordered ? 'ol' : 'ul';
            return (
              <Tag
                key={key}
                className={cn(
                  'ml-5 space-y-1',
                  block.ordered ? 'list-decimal' : 'list-disc',
                )}
              >
                {block.items.map((item, itemIndex) => (
                  <li key={itemIndex}>{renderInline(item, `${key}-${itemIndex}`)}</li>
                ))}
              </Tag>
            );
          }
          case 'quote':
            return (
              <blockquote
                key={key}
                className="border-l-2 border-subtle pl-3 text-xs italic text-faint"
              >
                {renderInline(block.text, key)}
              </blockquote>
            );
          case 'rule':
            return <hr key={key} className="border-subtle" />;
          default:
            return <p key={key}>{renderInline(block.text, key)}</p>;
        }
      })}
      {!blocks.length && <Fragment />}
    </div>
  );
}
