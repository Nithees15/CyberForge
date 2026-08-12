// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The brief panel and its Verify control.
 *
 * The behaviour worth pinning is the three-way verdict. `unverifiable` is
 * neither a pass nor a failure, and collapsing it into "wrong" would tell the
 * learner they failed at something the platform never actually checked.
 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { Lab } from '@cyberforge/shared-types';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/lib/api-client';
import { renderWithQuery } from '../../../tests/render';
import { LabBrief } from './LabBrief';

function lab(config: Record<string, unknown>, status: Lab['status'] = 'running'): Lab {
  return {
    id: 'lab-1',
    name: 'Target',
    status,
    config,
    services: [],
  } as unknown as Lab;
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe('LabBrief', () => {
  it('renders nothing when the lab declares neither a brief nor a check', () => {
    const { container } = renderWithQuery(<LabBrief lab={lab({})} />);

    expect(container).toBeEmptyDOMElement();
  });

  it('renders the brief as formatted markdown', () => {
    renderWithQuery(<LabBrief lab={lab({ brief_markdown: '## Goal\n\nFind the flag.' })} />);

    expect(screen.getByText('Goal')).toBeInTheDocument();
    expect(screen.getByText('Find the flag.')).toBeInTheDocument();
  });

  it('asks for an answer only when the check is a flag check', () => {
    renderWithQuery(
      <LabBrief lab={lab({ success_check: { type: 'container', service: 'web' } })} />,
    );

    expect(screen.queryByLabelText('Flag')).toBeNull();
    expect(screen.getByRole('button', { name: /verify/i })).toBeEnabled();
  });

  it('will not submit an empty flag', () => {
    renderWithQuery(
      <LabBrief lab={lab({ success_check: { type: 'flag', value_env: 'CTF_FLAG' } })} />,
    );

    expect(screen.getByRole('button', { name: /verify/i })).toBeDisabled();
  });

  it('refuses to verify a lab that is not running, and says why', () => {
    renderWithQuery(
      <LabBrief
        lab={lab({ success_check: { type: 'container', service: 'web' } }, 'stopped')}
      />,
    );

    expect(screen.getByRole('button', { name: /verify/i })).toBeDisabled();
    expect(screen.getByText(/start the lab first/i)).toBeInTheDocument();
  });

  it('reports a pass', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      passed: true,
      unverifiable: false,
      detail: 'The flag matched.',
      hint: null,
      checked_at: '2026-08-04T00:00:00Z',
    });

    renderWithQuery(
      <LabBrief lab={lab({ success_check: { type: 'container', service: 'web' } })} />,
    );
    await userEvent.click(screen.getByRole('button', { name: /verify/i }));

    expect(await screen.findByText('Objective met')).toBeInTheDocument();
    expect(screen.getByText('The flag matched.')).toBeInTheDocument();
  });

  it('shows the hint on a failure, not the answer', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      passed: false,
      unverifiable: false,
      detail: 'That is not the flag.',
      hint: 'Check the response headers.',
      checked_at: '2026-08-04T00:00:00Z',
    });

    renderWithQuery(
      <LabBrief lab={lab({ success_check: { type: 'flag', value_env: 'CTF_FLAG' } })} />,
    );
    // userEvent.type reads { as a key descriptor, so a literal brace is {{.
    await userEvent.type(screen.getByLabelText('Flag'), 'CYBERFORGE{{nope}');
    await userEvent.click(screen.getByRole('button', { name: /verify/i }));

    expect(await screen.findByText('Not yet')).toBeInTheDocument();
    expect(screen.getByText(/check the response headers/i)).toBeInTheDocument();
  });

  it('distinguishes unverifiable from failed', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      passed: false,
      unverifiable: true,
      detail: 'The check names a service this lab does not define.',
      hint: null,
      checked_at: '2026-08-04T00:00:00Z',
    });

    renderWithQuery(
      <LabBrief lab={lab({ success_check: { type: 'container', service: 'gone' } })} />,
    );
    await userEvent.click(screen.getByRole('button', { name: /verify/i }));

    expect(await screen.findByText('Could not verify')).toBeInTheDocument();
    expect(screen.queryByText('Not yet')).toBeNull();
    expect(screen.queryByText('Objective met')).toBeNull();
  });

  it('sends the typed flag to the verify endpoint', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      passed: true,
      unverifiable: false,
      detail: 'ok',
      hint: null,
      checked_at: '2026-08-04T00:00:00Z',
    });

    renderWithQuery(
      <LabBrief lab={lab({ success_check: { type: 'flag', value_env: 'CTF_FLAG' } })} />,
    );
    await userEvent.type(screen.getByLabelText('Flag'), 'CYBERFORGE{{yes}');
    await userEvent.click(screen.getByRole('button', { name: /verify/i }));

    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/labs/lab-1/verify', { answer: 'CYBERFORGE{yes}' }),
    );
  });
});
