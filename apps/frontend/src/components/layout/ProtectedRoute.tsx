// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Route guards for authentication and permissions. */

import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { ShieldAlert } from 'lucide-react';

import { EmptyState, Spinner } from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useAuthStore } from '@/lib/stores';

/**
 * Require an authenticated session.
 *
 * While the initial silent refresh is in flight we render a spinner rather than
 * redirecting — otherwise every page reload would bounce a signed-in user to
 * the login screen before their session is restored.
 */
export function RequireAuth({ children }: { children: ReactNode }) {
  const user = useAuthStore((s) => s.user);
  const isInitializing = useAuthStore((s) => s.isInitializing);
  const location = useLocation();

  if (isInitializing) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-canvas">
        <Spinner className="h-6 w-6" />
      </div>
    );
  }

  if (!user) {
    // Remember where they were headed so login can return them there.
    return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  }

  return <>{children}</>;
}

/**
 * Require a permission.
 *
 * Renders an explanatory panel rather than redirecting: silently bouncing a
 * user to the dashboard makes it look as though the link is broken.
 */
export function RequirePermission({
  permission,
  children,
}: {
  permission: string;
  children: ReactNode;
}) {
  const { can } = usePermission();

  if (!can(permission)) {
    return (
      <EmptyState
        icon={<ShieldAlert className="h-6 w-6" />}
        title="You don't have access to this page"
        description={`This page requires the "${permission}" permission. Ask an administrator if you need it.`}
      />
    );
  }

  return <>{children}</>;
}
