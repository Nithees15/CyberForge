// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The finding form must let the server derive severity from a CVSS vector.
 *
 * `FindingCreate.severity` is declared optional on the API for exactly one
 * reason: so that omitting it lets the CVSS vector decide. The form defaulted
 * the field to 'medium' and sent it on every request, so the derivation branch
 * was unreachable — a 9.8 critical vector was stored as medium, the risk score
 * and the report were wrong, and the hint under the input claimed the opposite.
 *
 * Nothing caught it. The backend half of this same defect (a schema default on
 * `severity`) was found by a smoke test against real PostgreSQL; the frontend
 * half had no test at all.
 */

import { describe, expect, it } from 'vitest';

import { buildFindingInput, emptyFinding } from './EngagementDetailPage';

describe('buildFindingInput', () => {
  it('omits severity entirely when the user did not choose one', () => {
    const input = buildFindingInput({
      ...emptyFinding(),
      title: 'Unauthenticated RCE',
      cvss_vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H',
    });

    // `in`, not a truthiness check: sending `severity: undefined` would
    // serialise to nothing here but is easy to reintroduce, and an explicit
    // null would be rejected by the server's pattern.
    expect('severity' in input).toBe(false);
    expect(input.cvss_vector).toBe('CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H');
  });

  it('sends severity when the user explicitly chose one', () => {
    const input = buildFindingInput({ ...emptyFinding(), title: 'x', severity: 'low' });

    expect(input.severity).toBe('low');
  });

  it('an explicit choice still wins alongside a vector', () => {
    const input = buildFindingInput({
      ...emptyFinding(),
      title: 'x',
      severity: 'info',
      cvss_vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H',
    });

    expect(input.severity).toBe('info');
  });

  it('normalises blank optional text to null rather than empty strings', () => {
    const input = buildFindingInput({ ...emptyFinding(), title: '  Spacey  ' });

    expect(input.title).toBe('Spacey');
    expect(input.cvss_vector).toBeNull();
    expect(input.summary).toBeNull();
    expect(input.template_id).toBeNull();
  });

  it('starts with no severity selected', () => {
    // The default is the whole fix; if this regresses to 'medium' the omission
    // above never happens in practice.
    expect(emptyFinding().severity).toBe('');
  });
});
