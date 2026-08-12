// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Authenticated application shell. */

import { Suspense, useEffect } from 'react';
import { Outlet, useLocation } from 'react-router-dom';

import { ErrorBoundary } from '@/components/layout/ErrorBoundary';
import { Spinner } from '@/components/ui';
import { useUiStore } from '@/lib/stores';
import { cn } from '@/lib/utils';

import { CommandPalette } from './CommandPalette';
import { Sidebar } from './Sidebar';
import { Topbar } from './Topbar';

export function AppLayout() {
  const { sidebarCollapsed, mobileNavOpen, setMobileNavOpen } = useUiStore();
  const location = useLocation();

  // Close the mobile drawer on navigation — leaving it open over the new page
  // is the classic mobile-nav bug.
  useEffect(() => {
    if (mobileNavOpen) setMobileNavOpen(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- pathname is the trigger
  }, [location.pathname]);

  return (
    <div className="min-h-dvh bg-canvas">
      <a href="#main-content" className="cf-skip-link">
        Skip to main content
      </a>

      <Sidebar />

      <div
        className={cn(
          'flex min-h-dvh flex-col transition-[padding] duration-200',
          sidebarCollapsed ? 'lg:pl-[4.25rem]' : 'lg:pl-60',
        )}
      >
        <Topbar />

        <main id="main-content" className="flex-1 px-4 py-5 sm:px-6 lg:px-8">
          {/* Keyed by pathname so a crash on one page does not persist after
              navigating away — the boundary resets with the route. */}
          <ErrorBoundary key={location.pathname} boundary={location.pathname}>
            <Suspense
              fallback={
                <div className="flex min-h-[40vh] items-center justify-center">
                  <Spinner className="h-6 w-6" />
                </div>
              }
            >
              <Outlet />
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>

      <CommandPalette />
    </div>
  );
}
