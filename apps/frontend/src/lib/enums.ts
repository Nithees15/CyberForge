// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Enumerated option lists for filter controls.
 *
 * These mirror `app/models/enums.py`. They lived inline in `LabsPage` and were
 * then copied into `TemplatesPage`, where the copy drifted — a filter offering
 * `web_security` returned nothing at all, because the server only knows `web`.
 * Declaring them once with the shared-types union as the element type means a
 * value the API does not accept is now a compile error rather than an empty
 * result list.
 *
 * Status is deliberately absent: the status *filter* is a curated subset that
 * omits transient states like `stopping`, which is a product decision rather
 * than a mirror of the enum, so it stays where that decision is made.
 */

import type { LabCategory, LabDifficulty } from '@cyberforge/shared-types';

export const LAB_CATEGORIES: readonly LabCategory[] = [
  'web',
  'network',
  'forensics',
  'reverse_engineering',
  'cryptography',
  'malware',
  'cloud',
  'active_directory',
  'osint',
  'blue_team',
  'red_team',
  'general',
];

export const LAB_DIFFICULTIES: readonly LabDifficulty[] = [
  'beginner',
  'intermediate',
  'advanced',
  'expert',
];
