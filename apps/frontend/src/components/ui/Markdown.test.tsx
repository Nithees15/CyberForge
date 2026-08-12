// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The brief renderer.
 *
 * The load-bearing property is that a brief can come from an imported
 * `.cyberforge.json` written by someone else, so nothing in it may become
 * markup. The rest is ordinary formatting.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Markdown } from './Markdown';

describe('Markdown', () => {
  it('renders headings, paragraphs and lists', () => {
    const { container } = render(
      <Markdown>{'# Title\n\nSome prose.\n\n- one\n- two\n\n1. first\n2. second'}</Markdown>,
    );

    expect(screen.getByText('Title').tagName).toBe('H3');
    expect(screen.getByText('Some prose.')).toBeInTheDocument();
    expect(container.querySelectorAll('ul li')).toHaveLength(2);
    expect(container.querySelectorAll('ol li')).toHaveLength(2);
  });

  it('renders inline code, bold and italic', () => {
    const { container } = render(<Markdown>{'Use `curl` for **this** and *that*.'}</Markdown>);

    expect(container.querySelector('code')?.textContent).toBe('curl');
    expect(container.querySelector('strong')?.textContent).toBe('this');
    expect(container.querySelector('em')?.textContent).toBe('that');
  });

  it('renders a fenced code block verbatim', () => {
    const { container } = render(
      <Markdown>{'```\nnmap -sV 10.0.0.5\n# **not** bold in here\n```'}</Markdown>,
    );

    const block = container.querySelector('pre code');
    expect(block?.textContent).toBe('nmap -sV 10.0.0.5\n# **not** bold in here');
    expect(container.querySelector('pre strong')).toBeNull();
  });

  it('does not close an unterminated fence by swallowing the document', () => {
    const { container } = render(<Markdown>{'```\nstill code'}</Markdown>);

    expect(container.querySelector('pre code')?.textContent).toBe('still code');
  });

  it('escapes HTML rather than rendering it', () => {
    const { container } = render(
      <Markdown>{'<img src=x onerror="alert(1)"> and <b>bold</b>'}</Markdown>,
    );

    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
    expect(container.textContent).toContain('<img src=x onerror="alert(1)">');
  });

  it('renders an http link but refuses a javascript: one', () => {
    const { container } = render(
      <Markdown>{'[safe](https://example.com) and [bad](javascript:alert(1))'}</Markdown>,
    );

    const links = container.querySelectorAll('a');
    expect(links).toHaveLength(1);
    expect(links[0]?.getAttribute('href')).toBe('https://example.com');
    // The label survives — a blocked link must not silently vanish.
    expect(container.textContent).toContain('bad');
  });

  it('opens external links safely', () => {
    const { container } = render(<Markdown>{'[x](https://example.com)'}</Markdown>);

    const link = container.querySelector('a');
    expect(link?.getAttribute('rel')).toContain('noopener');
    expect(link?.getAttribute('target')).toBe('_blank');
  });

  it('renders blockquotes and rules', () => {
    const { container } = render(<Markdown>{'> careful\n\n---\n\nafter'}</Markdown>);

    expect(container.querySelector('blockquote')?.textContent).toBe('careful');
    expect(container.querySelector('hr')).not.toBeNull();
  });

  it('renders nothing for an empty brief', () => {
    const { container } = render(<Markdown>{'   \n\n  '}</Markdown>);

    expect(container.textContent).toBe('');
  });
});
