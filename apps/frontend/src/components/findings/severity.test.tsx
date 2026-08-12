// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import {
  EngagementStatusBadge,
  FindingStatusBadge,
  SEVERITY_ORDER,
  SEVERITY_WEIGHT,
  SeverityBadge,
  SeverityBar,
  severityBarClass,
  severityClass,
} from './severity';

describe('severity ordering', () => {
  it('runs most to least severe', () => {
    expect(SEVERITY_ORDER).toEqual(['critical', 'high', 'medium', 'low', 'info']);
  });

  it('weights match the backend risk score', () => {
    // These must agree with EngagementService.statistics(), or the headline
    // number the UI shows will disagree with the one in the report.
    expect(SEVERITY_WEIGHT).toEqual({ critical: 10, high: 6, medium: 3, low: 1, info: 0 });
  });

  it('assigns a distinct colour to every severity', () => {
    const classes = SEVERITY_ORDER.map(severityClass);
    expect(new Set(classes).size).toBe(SEVERITY_ORDER.length);
  });

  it('falls back to the info style for an unknown severity', () => {
    expect(severityClass('nonsense')).toBe(severityClass('info'));
    expect(severityBarClass('nonsense')).toBe(severityBarClass('info'));
  });
});

describe('SeverityBadge', () => {
  it('renders the severity', () => {
    render(<SeverityBadge severity="critical" />);
    expect(screen.getByText('critical')).toBeInTheDocument();
  });

  it('shows a CVSS score to one decimal place when present', () => {
    render(<SeverityBadge severity="high" score={7.5} />);
    expect(screen.getByText('7.5')).toBeInTheDocument();
  });

  it('omits the score when there is none', () => {
    const { container } = render(<SeverityBadge severity="low" score={null} />);
    expect(container.querySelector('.font-mono')).toBeNull();
  });

  it('renders a zero score rather than treating it as absent', () => {
    render(<SeverityBadge severity="info" score={0} />);
    expect(screen.getByText('0.0')).toBeInTheDocument();
  });
});

describe('SeverityBar', () => {
  it('renders nothing when there are no findings', () => {
    // An empty bar reads as "we measured and found zero", which is a different
    // claim from "nothing recorded yet".
    const { container } = render(<SeverityBar counts={{ critical: 0, high: 0 }} />);
    expect(container.firstChild).toBeNull();
  });

  it('describes the distribution for assistive technology', () => {
    render(<SeverityBar counts={{ critical: 2, low: 1 }} />);
    expect(screen.getByRole('img')).toHaveAccessibleName('2 critical, 1 low');
  });

  it('sizes each segment proportionally', () => {
    render(<SeverityBar counts={{ critical: 1, high: 3 }} />);
    const widths = Array.from(screen.getByRole('img').children).map(
      (element) => (element as HTMLElement).style.width,
    );
    expect(widths).toEqual(['25%', '75%']);
  });
});

describe('status badges', () => {
  it('renders finding status with underscores humanised', () => {
    render(<FindingStatusBadge status="accepted_risk" />);
    expect(screen.getByText('accepted risk')).toBeInTheDocument();
  });

  it('renders engagement status', () => {
    render(<EngagementStatusBadge status="reporting" />);
    expect(screen.getByText('reporting')).toBeInTheDocument();
  });

  it('does not throw on an unrecognised status', () => {
    expect(() => render(<FindingStatusBadge status="brand-new" />)).not.toThrow();
  });
});
