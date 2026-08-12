// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * ESLint configuration.
 *
 * `npm run lint` existed in `package.json` and `eslint` was a devDependency,
 * but no config file was ever committed — so the script failed with "couldn't
 * find eslint.config.js" and lint had never once run against this codebase.
 * CI did not call it either, so nothing noticed.
 *
 * The rule set is deliberately narrow. `tsc --strict` and the type-aware
 * `typescript-eslint` recommendations already cover most of what a lint pass
 * would catch here, and turning on a large opinionated set against a codebase
 * this size would produce hundreds of findings that say nothing about
 * correctness. What is enabled are the rules that catch *bugs* — the classes
 * this project has actually hit.
 */

import js from '@eslint/js';
import reactHooks from 'eslint-plugin-react-hooks';
import globals from 'globals';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    ignores: ['dist/**', 'coverage/**', 'node_modules/**', '*.config.js', '*.config.ts'],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: { ...globals.browser, ...globals.es2021 },
    },
    plugins: { 'react-hooks': reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,

      // The dependency-array rule is the one that matters most here: a stale
      // closure or a missing dependency is exactly how the dialog focus bug and
      // the form-reset bugs happened. Warn rather than error — several
      // deliberate omissions are documented with an inline disable.
      'react-hooks/exhaustive-deps': 'warn',

      // Off, deliberately, and this is the one exception worth explaining.
      //
      // It fires on "reset derived state when the identity of the thing being
      // edited changes" — resetting a form when a drawer opens on a different
      // service, clearing a chart series when the container id changes. That is
      // the established pattern across ten components here, and several
      // instances exist *because* they fix real bugs (a drawer reopening with
      // the previous record's values, a graph seeded with another container's
      // samples).
      //
      // React's recommended alternative is a `key` prop that remounts the
      // subtree. That is the better design and it is how `ExecConsole` is now
      // wired, but converting the remaining components is an architectural
      // change, not a lint fix — and leaving the rule on at `error` would mean
      // fifteen inline disables that say nothing.
      'react-hooks/set-state-in-effect': 'off',

      // Unused code is dead weight, but an underscore prefix is the accepted
      // way to say "required by the signature, deliberately unused".
      '@typescript-eslint/no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_', caughtErrorsIgnorePattern: '^_' },
      ],

      // `any` defeats the point of the strict compiler settings.
      '@typescript-eslint/no-explicit-any': 'warn',

      // Bug classes, not style.
      eqeqeq: ['error', 'always', { null: 'ignore' }],
      'no-console': ['warn', { allow: ['warn', 'error'] }],
    },
  },
  {
    // Tests reach into internals and stub things; the strictness above gets in
    // the way without catching anything real.
    files: ['**/*.test.{ts,tsx}'],
    languageOptions: { globals: { ...globals.node } },
    rules: {
      '@typescript-eslint/no-explicit-any': 'off',
      'no-console': 'off',
    },
  },
);
