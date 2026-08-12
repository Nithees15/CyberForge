// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Toast notifications rendered from the toast store. */

import { useEffect } from 'react';
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from 'lucide-react';

import { type Toast, type ToastLevel, useToastStore } from '@/lib/stores';
import { cn } from '@/lib/utils';

const TONE: Record<ToastLevel, { icon: typeof Info; className: string }> = {
  success: { icon: CheckCircle2, className: 'text-success' },
  error: { icon: AlertCircle, className: 'text-danger' },
  warning: { icon: AlertTriangle, className: 'text-warning' },
  info: { icon: Info, className: 'text-info' },
};

function ToastItem({ toast }: { toast: Toast }) {
  const dismiss = useToastStore((s) => s.dismiss);
  const { icon: Icon, className } = TONE[toast.level];

  useEffect(() => {
    // duration 0 means "stay until dismissed" — used for errors, so a failure
    // message is never lost before it has been read.
    if (toast.duration <= 0) return;
    const timer = setTimeout(() => dismiss(toast.id), toast.duration);
    return () => clearTimeout(timer);
  }, [toast.id, toast.duration, dismiss]);

  return (
    <div
      // Errors interrupt; everything else waits for a pause in screen-reader output.
      role={toast.level === 'error' ? 'alert' : 'status'}
      aria-live={toast.level === 'error' ? 'assertive' : 'polite'}
      className={cn(
        'pointer-events-auto flex w-full max-w-sm animate-[slide-up_0.22s_var(--ease-out-quart)] gap-3',
        'rounded-xl border border-subtle bg-surface-overlay p-3.5 shadow-[var(--shadow-overlay)]',
      )}
    >
      <Icon className={cn('mt-0.5 h-4 w-4 shrink-0', className)} aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-2 text-sm font-medium text-content">
          <span className="min-w-0 flex-1">{toast.title}</span>
          {toast.count > 1 && (
            <span
              className="shrink-0 rounded-full bg-surface-raised px-1.5 py-0.5 text-[0.625rem] text-muted"
              title={`This message has repeated ${toast.count} times`}
            >
              ×{toast.count}
            </span>
          )}
        </p>
        {toast.description && (
          <p className="mt-0.5 whitespace-pre-line break-words text-xs text-muted">
            {toast.description}
          </p>
        )}
      </div>
      <button
        type="button"
        onClick={() => dismiss(toast.id)}
        aria-label="Dismiss notification"
        className="-m-1 shrink-0 self-start rounded p-1 text-faint transition-colors hover:text-content"
      >
        <X className="h-3.5 w-3.5" aria-hidden />
      </button>
    </div>
  );
}

export function Toaster() {
  const toasts = useToastStore((s) => s.toasts);
  if (!toasts.length) return null;

  return (
    <div
      // A plain region: each toast already declares its own `role`/`aria-live`,
      // and nesting live regions makes announcements unpredictable.
      role="region"
      aria-label="Notifications"
      // Bounded and scrollable. Errors never auto-dismiss, so an unbounded
      // column grew past the top of the viewport and the oldest cards became
      // unreachable — including their dismiss buttons.
      className="pointer-events-none fixed bottom-4 right-4 z-[60] flex max-h-[80vh] w-full max-w-sm flex-col gap-2 overflow-y-auto"
    >
      {toasts.map((toast) => (
        <ToastItem key={toast.id} toast={toast} />
      ))}
    </div>
  );
}
