// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The Content-Security-Policy and the inline script it allows must agree.
 *
 * `index.html` carries one inline script — the pre-paint theme guard that stops
 * a light-theme user seeing a dark flash. The CSP admits it by **hash**, not by
 * `'unsafe-inline'`, so the policy still blocks anything injected.
 *
 * A hash is exact. Reformat that script by one space and every page silently
 * loses its theme guard, with a console violation nobody reads in production.
 * Recomputing it here turns that into a failed test.
 *
 * Also asserts the policy is repeated in every `location` that declares an
 * `add_header` of its own — nginx drops *all* inherited headers the moment a
 * level declares one, which already cost this file its whole header set once.
 */

import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const read = (relative: string) =>
  readFileSync(fileURLToPath(new URL(relative, import.meta.url)), 'utf-8');

const html = read('../../index.html');
const nginx = read('../../../../docker/frontend/nginx.conf');

/** Every `<script>…</script>` with no `src`, in document order. */
function inlineScripts(source: string): string[] {
  return [...source.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map(
    (match) => match[1] ?? '',
  );
}

function cspHash(body: string): string {
  return `sha256-${createHash('sha256').update(body, 'utf-8').digest('base64')}`;
}

describe('Content-Security-Policy', () => {
  it('is declared at all', () => {
    expect(nginx).toContain('add_header Content-Security-Policy');
  });

  it('allows every inline script in index.html by hash', () => {
    const scripts = inlineScripts(html);
    expect(scripts.length).toBeGreaterThan(0);

    for (const body of scripts) {
      expect(nginx, `no CSP hash for an inline script in index.html`).toContain(cspHash(body));
    }
  });

  it('declares no more script hashes than there are inline scripts', () => {
    // A stale hash left behind after a script is removed keeps admitting
    // whatever still matches it.
    const declared = new Set([...nginx.matchAll(/'(sha256-[A-Za-z0-9+/=]+)'/g)].map((m) => m[1]));
    const actual = new Set(inlineScripts(html).map(cspHash));

    expect([...declared].sort()).toEqual([...actual].sort());
  });

  it('does not fall back to unsafe-inline for scripts', () => {
    // The whole point of the hash. `'unsafe-inline'` in `script-src` would
    // readmit exactly what the policy exists to block.
    const scriptSrc = /script-src ([^;"]*)/.exec(nginx)?.[1] ?? '';
    expect(scriptSrc).not.toContain('unsafe-inline');
    expect(scriptSrc).not.toContain('unsafe-eval');
  });

  it('forbids the directives an XSS would reach for', () => {
    for (const directive of ["object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'"]) {
      expect(nginx).toContain(directive);
    }
  });

  it('is repeated in every location that declares an add_header of its own', () => {
    // nginx inherits `add_header` from an outer level ONLY when the current
    // level declares none. One `add_header Cache-Control` inside `location /`
    // silently discarded the entire server-level set — the bug this guards.
    const blocks = nginx.split(/\n\s*location\s/).slice(1);

    for (const block of blocks) {
      const body = block.slice(0, block.indexOf('\n    }'));
      if (!body.includes('add_header')) continue;
      expect(body, `a location declares add_header but no CSP:\n${body}`).toContain(
        'Content-Security-Policy',
      );
    }
  });
});
