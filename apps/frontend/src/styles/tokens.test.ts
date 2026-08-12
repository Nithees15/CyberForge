// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Semantic colour classes must reference tokens that actually exist.
 *
 * `bg-surface-1` and `bg-surface-2` were used at fourteen sites — including the
 * body of every Drawer in the app — but neither token was ever defined. Tailwind
 * v4 emits nothing for an unknown token, so the class was a silent no-op and the
 * drawers rendered with no background at all: the dimmed page showed straight
 * through the form. Nothing failed, nothing warned, and it survived every gate.
 *
 * Reading the stylesheet and the source is crude, but it catches the whole class
 * of defect — a typo'd or invented token — at the only moment it is cheap.
 */

import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * Locate `src` whether the runner starts in the workspace or the repo root.
 *
 * `import.meta.url` is not a file URL under this transform, so it cannot be
 * used; the working directory differs between `npm test` and a targeted
 * `vitest --root` run.
 */
function locateSrc(): string {
  for (const candidate of ['src', join('apps', 'frontend', 'src')]) {
    const full = resolve(process.cwd(), candidate);
    if (existsSync(join(full, 'styles', 'index.css'))) return full;
  }
  throw new Error('could not locate the frontend src directory');
}

const SRC = locateSrc();

/**
 * Families where the utility name *is* the token name, so the check is exact.
 *
 * Deliberately narrow. `border-subtle` resolves to `--color-border-subtle`, so
 * the utility prefix and the token prefix overlap and a naive rule would either
 * miss real misses or flag Tailwind's own `border-t`. Checking only the families
 * that map one-to-one keeps the test honest about what it verifies.
 */
const FAMILIES = ['surface', 'accent', 'success', 'warning', 'danger', 'info'];

/** Colour utilities that resolve their suffix against `--color-*`. */
const PREFIXES = ['bg', 'text', 'border', 'ring', 'outline', 'fill', 'stroke', 'from', 'via', 'to'];

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx)$/.test(entry) && !/\.test\.(ts|tsx)$/.test(entry) ? [full] : [];
  });
}

function definedTokens(): Set<string> {
  const css = readFileSync(join(SRC, 'styles', 'index.css'), 'utf8');
  const tokens = new Set<string>();
  for (const match of css.matchAll(/--color-([a-z0-9-]+)\s*:/g)) {
    if (match[1]) tokens.add(match[1]);
  }
  return tokens;
}

describe('semantic colour tokens', () => {
  const tokens = definedTokens();

  it('defines the surface tokens the kit relies on', () => {
    // A sanity check on the parser itself — if this fails the regex is wrong,
    // not the source.
    expect(tokens.has('surface')).toBe(true);
    expect(tokens.has('surface-raised')).toBe(true);
  });

  const pattern = new RegExp(
    `\\b(?:${PREFIXES.join('|')})-(${FAMILIES.join('|')})((?:-[a-z0-9]+)*)\\b`,
    'g',
  );

  /** Every `bg-surface-…`-style utility in the source, as token names. */
  function usedTokens(): { file: string; utility: string; token: string }[] {
    return sourceFiles(SRC).flatMap((file) =>
      [...readFileSync(file, 'utf8').matchAll(pattern)].map((match) => ({
        file: file.slice(SRC.length),
        utility: match[0],
        token: `${match[1]}${match[2] ?? ''}`,
      })),
    );
  }

  it('actually inspects the source', () => {
    // Without this the suite would pass just as happily against a regex that
    // matches nothing, which is how a green test hides a real miss.
    expect(usedTokens().length).toBeGreaterThan(20);
  });

  it('never references an undefined token', () => {
    const offenders = usedTokens()
      .filter((use) => !tokens.has(use.token))
      .map((use) => `${use.file}: ${use.utility}`);

    expect(offenders).toEqual([]);
  });

  it('would catch the defect it exists for', () => {
    // `bg-surface-1` and `bg-surface-2` were used at fourteen sites and defined
    // nowhere. Pin that the rule rejects them, so the guard cannot be weakened
    // into uselessness without a test failing.
    for (const bad of ['bg-surface-1', 'bg-surface-2', 'text-danger-bright']) {
      const match = [...bad.matchAll(pattern)][0];
      expect(match, `${bad} should be recognised as a token reference`).toBeDefined();
      expect(tokens.has(`${match?.[1]}${match?.[2] ?? ''}`)).toBe(false);
    }
  });
});
