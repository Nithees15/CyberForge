// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { Badge, Button, ConfirmDialog, EmptyState, ErrorState, Input, Meter, Modal, Stat } from './index';

describe('Button', () => {
  it('renders its label and handles clicks', async () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>Start lab</Button>);

    await userEvent.click(screen.getByRole('button', { name: 'Start lab' }));
    expect(onClick).toHaveBeenCalledOnce();
  });

  it('is disabled and marked busy while loading', async () => {
    const onClick = vi.fn();
    render(
      <Button loading onClick={onClick}>
        Saving
      </Button>,
    );

    const button = screen.getByRole('button');
    expect(button).toBeDisabled();
    // The spinner alone conveys nothing to a screen reader.
    expect(button).toHaveAttribute('aria-busy', 'true');

    await userEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it('does not fire when disabled', async () => {
    const onClick = vi.fn();
    render(
      <Button disabled onClick={onClick}>
        Nope
      </Button>,
    );
    await userEvent.click(screen.getByRole('button'));
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe('Input', () => {
  it('associates its label with the control', () => {
    render(<Input label="Lab name" />);
    expect(screen.getByLabelText('Lab name')).toBeInTheDocument();
  });

  it('exposes errors to assistive technology', () => {
    render(<Input label="Name" error="Name is required" />);

    const input = screen.getByLabelText('Name');
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAttribute('aria-describedby');
    // role="alert" so the message is announced, not merely displayed.
    expect(screen.getByRole('alert')).toHaveTextContent('Name is required');
  });

  it('renders a hint when there is no error', () => {
    render(<Input label="Slug" hint="Lowercase, hyphenated" />);
    expect(screen.getByText('Lowercase, hyphenated')).toBeInTheDocument();
  });

  it('shows the error instead of the hint when both are given', () => {
    render(<Input label="Slug" hint="A hint" error="An error" />);
    expect(screen.queryByText('A hint')).not.toBeInTheDocument();
    expect(screen.getByText('An error')).toBeInTheDocument();
  });
});

describe('Modal', () => {
  it('renders nothing when closed', () => {
    render(
      <Modal open={false} onClose={vi.fn()} title="Hidden">
        body
      </Modal>,
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('is a labelled modal dialog when open', () => {
    render(
      <Modal open onClose={vi.fn()} title="Create a lab">
        body
      </Modal>,
    );

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(dialog).toHaveAccessibleName('Create a lab');
  });

  it('closes on Escape', async () => {
    const onClose = vi.fn();
    render(
      <Modal open onClose={onClose} title="Closable">
        body
      </Modal>,
    );

    await userEvent.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });

  it('closes via the close button', async () => {
    const onClose = vi.fn();
    render(
      <Modal open onClose={onClose} title="Closable">
        body
      </Modal>,
    );

    await userEvent.click(screen.getByRole('button', { name: /close dialog/i }));
    expect(onClose).toHaveBeenCalled();
  });
});

describe('ConfirmDialog', () => {
  it('confirms and cancels distinctly', async () => {
    const onConfirm = vi.fn();
    const onClose = vi.fn();
    render(
      <ConfirmDialog
        open
        onClose={onClose}
        onConfirm={onConfirm}
        title="Delete this lab?"
        description="This cannot be undone."
        confirmLabel="Delete lab"
        destructive
      />,
    );

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onClose).toHaveBeenCalled();
    expect(onConfirm).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('button', { name: 'Delete lab' }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('disables cancel while the action is in flight', () => {
    render(
      <ConfirmDialog open loading onClose={vi.fn()} onConfirm={vi.fn()} title="Working" />,
    );
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
  });
});

describe('Meter', () => {
  it('exposes an accessible value', () => {
    render(<Meter value={45} label="CPU" />);
    const meter = screen.getByRole('meter', { name: 'CPU' });
    expect(meter).toHaveAttribute('aria-valuenow', '45');
    expect(meter).toHaveAttribute('aria-valuemin', '0');
    expect(meter).toHaveAttribute('aria-valuemax', '100');
  });

  it('clamps values outside the range', () => {
    const { rerender } = render(<Meter value={150} label="Over" />);
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuenow', '100');

    rerender(<Meter value={-20} label="Under" />);
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuenow', '0');
  });

  it('scales against a custom maximum', () => {
    render(<Meter value={5} max={20} label="Scaled" />);
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuenow', '25');
  });
});

describe('EmptyState and ErrorState', () => {
  it('renders an empty state with an action', async () => {
    const onAction = vi.fn();
    render(
      <EmptyState
        title="No labs yet"
        description="Create your first lab."
        action={<Button onClick={onAction}>New lab</Button>}
      />,
    );

    expect(screen.getByRole('heading', { name: 'No labs yet' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'New lab' }));
    expect(onAction).toHaveBeenCalled();
  });

  it('announces errors and offers a retry', async () => {
    const onRetry = vi.fn();
    render(<ErrorState title="Could not load labs" onRetry={onRetry} />);

    expect(screen.getByRole('alert')).toHaveTextContent('Could not load labs');
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});

describe('Badge and Stat', () => {
  it('renders badge content', () => {
    render(<Badge tone="success">running</Badge>);
    expect(screen.getByText('running')).toBeInTheDocument();
  });

  it('renders a stat with label, value and hint', () => {
    render(<Stat label="Running labs" value={3} hint="of 7 total" />);
    expect(screen.getByText('Running labs')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('of 7 total')).toBeInTheDocument();
  });
});
