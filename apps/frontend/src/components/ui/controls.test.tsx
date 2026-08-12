// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { tokenize } from '@/components/containers/ExecConsole';

import { KeyValueEditor, ListEditor, LogViewer, Sparkline, Tabs } from './controls';

describe('Tabs', () => {
  const tabs = [
    { id: 'a', label: 'Alpha', content: <p>Alpha panel</p> },
    { id: 'b', label: 'Beta', content: <p>Beta panel</p> },
    { id: 'c', label: 'Gamma', content: <p>Gamma panel</p> },
  ];

  it('renders only the active panel', () => {
    render(<Tabs tabs={tabs} active="b" onChange={() => {}} />);
    expect(screen.getByText('Beta panel')).toBeInTheDocument();
    expect(screen.queryByText('Alpha panel')).toBeNull();
  });

  it('marks the active tab for assistive technology', () => {
    render(<Tabs tabs={tabs} active="b" onChange={() => {}} />);
    expect(screen.getByRole('tab', { name: 'Beta' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Alpha' })).toHaveAttribute('aria-selected', 'false');
  });

  it('moves with the arrow keys and wraps', async () => {
    const onChange = vi.fn();
    render(<Tabs tabs={tabs} active="c" onChange={onChange} />);

    await userEvent.click(screen.getByRole('tab', { name: 'Gamma' }));
    await userEvent.keyboard('{ArrowRight}');

    // Without wrapping, a keyboard user cannot reach the first tab from the last.
    expect(onChange).toHaveBeenLastCalledWith('a');
  });

  it('jumps to the ends with Home and End', async () => {
    const onChange = vi.fn();
    render(<Tabs tabs={tabs} active="b" onChange={onChange} />);

    await userEvent.click(screen.getByRole('tab', { name: 'Beta' }));
    await userEvent.keyboard('{End}');
    expect(onChange).toHaveBeenLastCalledWith('c');

    await userEvent.keyboard('{Home}');
    expect(onChange).toHaveBeenLastCalledWith('a');
  });

  it('falls back to the first tab when the active id is unknown', () => {
    render(<Tabs tabs={tabs} active="nonexistent" onChange={() => {}} />);
    expect(screen.getByText('Alpha panel')).toBeInTheDocument();
  });
});

describe('ListEditor', () => {
  it('adds on Enter', async () => {
    const onChange = vi.fn();
    render(<ListEditor label="Networks" value={[]} onChange={onChange} />);

    await userEvent.type(screen.getByLabelText('Networks'), 'dmz{Enter}');
    expect(onChange).toHaveBeenCalledWith(['dmz']);
  });

  it('ignores a duplicate rather than erroring', async () => {
    const onChange = vi.fn();
    render(<ListEditor label="Networks" value={['dmz']} onChange={onChange} />);

    await userEvent.type(screen.getByLabelText('Networks'), 'dmz{Enter}');
    expect(onChange).not.toHaveBeenCalled();
  });

  it('ignores whitespace-only input', async () => {
    const onChange = vi.fn();
    render(<ListEditor label="Networks" value={[]} onChange={onChange} />);

    await userEvent.type(screen.getByLabelText('Networks'), '   {Enter}');
    expect(onChange).not.toHaveBeenCalled();
  });

  it('removes an entry', async () => {
    const onChange = vi.fn();
    render(<ListEditor label="Networks" value={['dmz', 'internal']} onChange={onChange} />);

    await userEvent.click(screen.getByLabelText('Remove dmz'));
    expect(onChange).toHaveBeenCalledWith(['internal']);
  });

  it('hides editing controls when disabled', () => {
    render(<ListEditor label="Networks" value={['dmz']} onChange={() => {}} disabled />);
    expect(screen.queryByLabelText('Remove dmz')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add' })).toBeNull();
  });
});

describe('KeyValueEditor', () => {
  it('adds a pair', async () => {
    const onChange = vi.fn();
    render(<KeyValueEditor label="Environment" value={{}} onChange={onChange} />);

    await userEvent.type(screen.getByLabelText('Environment name'), 'DEBUG');
    await userEvent.type(screen.getByLabelText('Environment value'), 'true{Enter}');

    expect(onChange).toHaveBeenCalledWith({ DEBUG: 'true' });
  });

  it('edits an existing value in place', async () => {
    const onChange = vi.fn();
    render(<KeyValueEditor label="Environment" value={{ DEBUG: 'false' }} onChange={onChange} />);

    await userEvent.type(screen.getByLabelText('Value for DEBUG'), 'x');
    expect(onChange).toHaveBeenCalledWith({ DEBUG: 'falsex' });
  });

  it('removes a pair', async () => {
    const onChange = vi.fn();
    render(
      <KeyValueEditor label="Environment" value={{ A: '1', B: '2' }} onChange={onChange} />,
    );

    await userEvent.click(screen.getByLabelText('Remove A'));
    expect(onChange).toHaveBeenCalledWith({ B: '2' });
  });

  it('masks values when they are secret', () => {
    render(
      <KeyValueEditor label="Headers" value={{ TOKEN: 'abc' }} onChange={() => {}} secretValues />,
    );
    expect(screen.getByLabelText('Value for TOKEN')).toHaveAttribute('type', 'password');
  });
});

describe('LogViewer', () => {
  it('shows an empty message when there is nothing', () => {
    render(<LogViewer lines={[]} follow onFollowChange={() => {}} emptyMessage="Nothing yet." />);
    expect(screen.getByText('Nothing yet.')).toBeInTheDocument();
  });

  it('filters case-insensitively', () => {
    render(
      <LogViewer
        lines={['GET /ok 200', 'GET /bad 500']}
        follow
        onFollowChange={() => {}}
        filter="500"
      />,
    );
    expect(screen.getByText('GET /bad 500')).toBeInTheDocument();
    expect(screen.queryByText('GET /ok 200')).toBeNull();
  });

  it('explains an empty result caused by the filter', () => {
    render(<LogViewer lines={['one']} follow onFollowChange={() => {}} filter="zzz" />);
    expect(screen.getByText('No lines match "zzz".')).toBeInTheDocument();
  });
});

describe('Sparkline', () => {
  it('renders nothing below two points', () => {
    const { container } = render(<Sparkline values={[5]} label="CPU" />);
    expect(container.querySelector('svg')).toBeNull();
  });

  it('describes the latest value for assistive technology', () => {
    render(<Sparkline values={[10, 20, 30]} max={100} label="CPU" />);
    expect(screen.getByRole('img')).toHaveAccessibleName('CPU: 30.0, 3 samples');
  });

  it('scales against a fixed ceiling when given one', () => {
    // With max=100 a value of 50 sits at the vertical midpoint. Without a fixed
    // ceiling the series would be normalised to its own maximum, which makes a
    // flat-but-low line look alarming.
    render(<Sparkline values={[0, 50]} max={100} label="CPU" />);
    const points = screen.getByRole('img').querySelector('polyline')?.getAttribute('points');
    expect(points).toBe('0.00,100.00 100.00,50.00');
  });
});

describe('command tokenizer', () => {
  it('splits on whitespace', () => {
    expect(tokenize('ls -la /tmp')).toEqual(['ls', '-la', '/tmp']);
  });

  it('keeps quoted arguments together', () => {
    expect(tokenize('cat "/var/log/my app.log"')).toEqual(['cat', '/var/log/my app.log']);
    expect(tokenize("sh -c 'ls | wc -l'")).toEqual(['sh', '-c', 'ls | wc -l']);
  });

  it('collapses repeated whitespace', () => {
    expect(tokenize('  ps   aux  ')).toEqual(['ps', 'aux']);
  });

  it('returns nothing for an empty line', () => {
    expect(tokenize('   ')).toEqual([]);
  });

  it('does not interpret shell metacharacters', () => {
    // There is no shell here — a pipe is just an argument. Pretending otherwise
    // would silently drop half the command.
    expect(tokenize('ls | grep x')).toEqual(['ls', '|', 'grep', 'x']);
  });
});
