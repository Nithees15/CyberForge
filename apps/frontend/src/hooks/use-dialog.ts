// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Shared behaviour for anything that renders as a modal dialog.
 *
 * `Modal` and `Drawer` each had their own partial version of this, and both had
 * the same two defects.
 *
 * **Focus was stolen on a timer.** The effect listed `onClose` in its
 * dependencies, and every call site passes an inline `onClose={() =>
 * setX(false)}` — a new function identity on each parent render. On any page
 * that polls (the dashboard at 15s, containers at 15s, jobs at 10s,
 * notifications at 60s) the effect tore down and re-ran on that cadence,
 * yanking focus back to the first focusable element mid-typing.
 *
 * **There was no focus trap.** Tab walked straight out of the dialog and into
 * the page behind it, which for a modal is the one thing the pattern exists to
 * prevent.
 */

import { type RefObject, useEffect, useRef } from 'react';

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

function focusableWithin(container: HTMLElement | null): HTMLElement[] {
  if (!container) return [];
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => element.offsetParent !== null || element === document.activeElement,
  );
}

export function useDialogBehaviour(
  open: boolean,
  onClose: () => void,
  container: RefObject<HTMLElement | null>,
): void {
  // Held in a ref so a new `onClose` identity from a parent re-render cannot
  // re-trigger the effect below. The latest function is still the one called.
  //
  // Assigned in an effect rather than during render: a render may be discarded
  // under concurrent rendering, and mutating a ref on the way through makes the
  // result depend on renders that never committed.
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    if (!open) return;

    const previouslyFocused = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    // Focus the first control, or the dialog itself when it holds none.
    const first = focusableWithin(container.current)[0];
    if (first) first.focus();
    else container.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        close.current();
        return;
      }
      if (event.key !== 'Tab') return;

      const elements = focusableWithin(container.current);
      if (elements.length === 0) {
        event.preventDefault();
        return;
      }
      const firstElement = elements[0];
      const lastElement = elements[elements.length - 1];
      if (!firstElement || !lastElement) return;

      // Wrap at both ends, and pull focus back in if it has already escaped.
      const active = document.activeElement;
      if (!container.current?.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? lastElement : firstElement).focus();
        return;
      }
      if (event.shiftKey && active === firstElement) {
        event.preventDefault();
        lastElement.focus();
      } else if (!event.shiftKey && active === lastElement) {
        event.preventDefault();
        firstElement.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = previousOverflow;
      // Return focus to whatever opened the dialog, so a keyboard user is not
      // dropped at the top of the document.
      previouslyFocused?.focus?.();
    };
    // `onClose` is deliberately absent: it lives in a ref for the reason above.
  }, [open, container]);
}
