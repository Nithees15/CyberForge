// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Primary navigation sidebar. */

import { NavLink, useLocation } from 'react-router-dom';
import { ChevronLeft, ChevronRight, Shield } from 'lucide-react';

import { Kbd, Tooltip } from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useUiStore } from '@/lib/stores';
import { cn } from '@/lib/utils';

import { isNavItemActive, NAV_SECTIONS, type NavItem } from './navigation';

function SidebarLink({ item, collapsed }: { item: NavItem; collapsed: boolean }) {
  const location = useLocation();
  const active = isNavItemActive(item, location.pathname);
  const Icon = item.icon;

  const link = (
    <NavLink
      to={item.path}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'group flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors',
        collapsed && 'justify-center px-0',
        active
          ? 'bg-accent-soft text-accent'
          : 'text-muted hover:bg-surface-hover hover:text-content',
      )}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden />
      {!collapsed && <span className="truncate">{item.label}</span>}
    </NavLink>
  );

  // When collapsed the label is gone, so a tooltip is the only way to know
  // what an icon means.
  return collapsed ? <Tooltip label={item.label}>{link}</Tooltip> : link;
}

export function Sidebar() {
  const { sidebarCollapsed, toggleSidebar, mobileNavOpen, setMobileNavOpen, toggleCommandPalette } =
    useUiStore();
  const { can } = usePermission();

  const sections = NAV_SECTIONS.map((section) => ({
    ...section,
    items: section.items.filter((item) => !item.permission || can(item.permission)),
  })).filter((section) => section.items.length > 0);

  return (
    <>
      {/* Mobile scrim */}
      {mobileNavOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/50 backdrop-blur-sm lg:hidden"
          onClick={() => setMobileNavOpen(false)}
          aria-hidden
        />
      )}

      <aside
        aria-label="Main navigation"
        className={cn(
          'fixed inset-y-0 left-0 z-40 flex flex-col border-r border-subtle bg-surface',
          'transition-[width,transform] duration-200',
          sidebarCollapsed ? 'w-[4.25rem]' : 'w-60',
          // `invisible`, not just the transform. `-translate-x-full` moves the
          // drawer off-screen but leaves every link focusable, so on a phone
          // with the nav closed, tabbing from the top bar walked through ~14
          // invisible links before reaching the page. `visibility: hidden`
          // removes them from the tab order and the accessibility tree — and
          // unlike `aria-hidden` it can be scoped to the breakpoint, which
          // matters because `mobileNavOpen` is false on desktop too, where the
          // sidebar is permanently on-screen.
          mobileNavOpen
            ? 'translate-x-0'
            : 'invisible -translate-x-full lg:visible lg:translate-x-0',
        )}
      >
        {/* Brand */}
        <div
          className={cn(
            'flex h-14 shrink-0 items-center gap-2.5 border-b border-subtle px-4',
            sidebarCollapsed && 'justify-center px-0',
          )}
        >
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent">
            <Shield className="h-4 w-4" aria-hidden />
          </div>
          {!sidebarCollapsed && (
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold leading-tight">CyberForge</p>
              <p className="truncate text-[0.625rem] leading-tight text-faint">Laboratory platform</p>
            </div>
          )}
        </div>

        {/* Command palette trigger */}
        <div className={cn('px-3 pt-3', sidebarCollapsed && 'px-2')}>
          <button
            type="button"
            onClick={toggleCommandPalette}
            className={cn(
              'flex w-full items-center gap-2 rounded-lg border border-subtle bg-surface-raised',
              'px-2.5 py-1.5 text-xs text-faint transition-colors hover:border-strong hover:text-muted',
              sidebarCollapsed && 'justify-center px-0',
            )}
            aria-label="Open command palette"
          >
            <span aria-hidden>⌘</span>
            {!sidebarCollapsed && (
              <>
                <span className="flex-1 text-left">Search…</span>
                <Kbd>⌘K</Kbd>
              </>
            )}
          </button>
        </div>

        {/* Sections */}
        <nav className="flex-1 space-y-5 overflow-y-auto px-3 py-4">
          {sections.map((section) => (
            <div key={section.id}>
              {!sidebarCollapsed && (
                <p className="mb-1.5 px-3 text-[0.625rem] font-semibold uppercase tracking-wider text-faint">
                  {section.label}
                </p>
              )}
              <div className="space-y-0.5">
                {section.items.map((item) => (
                  <SidebarLink key={item.path} item={item} collapsed={sidebarCollapsed} />
                ))}
              </div>
            </div>
          ))}
        </nav>

        {/* Collapse toggle — desktop only; on mobile the drawer closes instead. */}
        <div className="hidden shrink-0 border-t border-subtle p-3 lg:block">
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className={cn(
              'flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs text-faint',
              'transition-colors hover:bg-surface-hover hover:text-muted',
              sidebarCollapsed && 'justify-center px-0',
            )}
          >
            {sidebarCollapsed ? (
              <ChevronRight className="h-4 w-4" aria-hidden />
            ) : (
              <>
                <ChevronLeft className="h-4 w-4" aria-hidden />
                <span>Collapse</span>
              </>
            )}
          </button>
        </div>
      </aside>
    </>
  );
}
