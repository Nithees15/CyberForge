// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Application top bar: page title, health pill, notifications, account menu. */

import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  Bell,
  ChevronDown,
  LogOut,
  Menu,
  Moon,
  Settings as SettingsIcon,
  Sun,
  User as UserIcon,
  WifiOff,
} from 'lucide-react';

import { Badge, Button, Kbd, Tooltip } from '@/components/ui';
import { useLogout } from '@/hooks/use-auth';
import { useLiveStatus } from '@/hooks/use-live-updates';
import { useDashboard, useNotifications, useUnreadCount, useMarkAllRead } from '@/hooks/use-platform';
import { useDeleteNotification } from '@/hooks/use-control';
import { useAuthStore, useThemeStore, useUiStore } from '@/lib/stores';
import { cn, formatRelativeTime } from '@/lib/utils';

import { ALL_NAV_ITEMS } from './navigation';

function usePageTitle(): string {
  const { pathname } = useLocation();
  const match = ALL_NAV_ITEMS.filter(
    (item) => item.path !== '/' && pathname.startsWith(item.path),
  ).sort((a, b) => b.path.length - a.path.length)[0];
  if (pathname === '/') return 'Dashboard';
  return match?.label ?? 'CyberForge';
}

/**
 * Whether the page is updating live or falling back to polling.
 *
 * Worth the pixels because the failure is otherwise invisible: a blocked
 * event stream looks exactly like a quiet system, and the user has no way to
 * tell whether what they are reading is current. Shown only when it is *not*
 * live — a permanent green "live" badge is decoration.
 */
function LiveIndicator() {
  const status = useLiveStatus();
  if (status === 'live' || status === 'off') return null;

  return (
    <Tooltip
      label={
        status === 'connecting'
          ? 'Connecting to live updates. The page is refreshing on a timer meanwhile.'
          : 'Live updates disconnected. The page is refreshing on a timer and will reconnect.'
      }
    >
      <span className="flex items-center gap-1.5 rounded-full border border-subtle px-2 py-0.5 text-[0.625rem] text-faint">
        <WifiOff className="h-3 w-3" aria-hidden />
        Polling
      </span>
    </Tooltip>
  );
}

/**
 * Overall platform health, derived from the dashboard's dependency list.
 *
 * Docker being down is reported as "degraded", not "unhealthy" — CyberForge
 * runs without it by design, and colouring that red would train users to ignore
 * the indicator.
 */
function HealthPill() {
  const { data } = useDashboard();
  if (!data) return null;

  const down = data.services.filter((s) => s.status === 'down');
  const degraded = data.services.filter((s) => s.status === 'degraded');

  const criticalDown = down.filter((s) => s.name !== 'Docker');
  const tone = criticalDown.length ? 'danger' : down.length || degraded.length ? 'warning' : 'success';
  const label = criticalDown.length
    ? `${criticalDown.length} service down`
    : down.length || degraded.length
      ? `${down.length + degraded.length} degraded`
      : 'All systems normal';

  const detail = [...down, ...degraded].map((s) => `${s.name}: ${s.status}`).join(' · ');

  return (
    <Link to="/settings#health" title={detail || 'All dependencies healthy'}>
      <Badge tone={tone} dot className="hidden sm:inline-flex">
        {label}
      </Badge>
    </Link>
  );
}

function NotificationsMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const { data: unread } = useUnreadCount();
  const { data: notifications } = useNotifications();
  const dismiss = useDeleteNotification();
  const markAllRead = useMarkAllRead();

  useEffect(() => {
    if (!open) return;
    const onClick = (event: MouseEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    document.addEventListener('keydown', onEscape);
    return () => {
      document.removeEventListener('mousedown', onClick);
      document.removeEventListener('keydown', onEscape);
    };
  }, [open]);

  const count = unread?.count ?? 0;

  return (
    <div ref={ref} className="relative">
      <Button
        variant="ghost"
        size="icon"
        onClick={() => setOpen((value) => !value)}
        aria-label={count ? `Notifications, ${count} unread` : 'Notifications'}
        aria-expanded={open}
        aria-haspopup="menu"
      >
        <Bell className="h-4 w-4" aria-hidden />
        {count > 0 && (
          <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-danger px-1 text-[0.5625rem] font-semibold text-white">
            {count > 99 ? '99+' : count}
          </span>
        )}
      </Button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 z-50 mt-2 w-80 overflow-hidden rounded-xl border border-subtle bg-surface-overlay shadow-[var(--shadow-overlay)]"
        >
          <div className="flex items-center justify-between border-b border-subtle px-4 py-2.5">
            <p className="text-xs font-semibold">Notifications</p>
            {count > 0 && (
              <button
                type="button"
                onClick={() => markAllRead.mutate()}
                className="text-[0.6875rem] text-accent hover:underline"
              >
                Mark all read
              </button>
            )}
          </div>

          <div className="max-h-80 overflow-y-auto">
            {!notifications?.length ? (
              <p className="px-4 py-8 text-center text-xs text-muted">You&rsquo;re all caught up.</p>
            ) : (
              notifications.slice(0, 15).map((item) => (
                <div
                  key={item.id}
                  className={cn(
                    'border-b border-subtle px-4 py-3 last:border-0',
                    !item.is_read && 'bg-accent-soft/40',
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <p className="text-xs font-medium text-content">{item.title}</p>
                    <span className="flex shrink-0 items-center gap-1.5">
                      <span className="text-[0.625rem] text-faint">
                        {formatRelativeTime(item.created_at)}
                      </span>
                      <button
                        type="button"
                        aria-label={`Dismiss ${item.title}`}
                        onClick={() => dismiss.mutate(item.id)}
                        className="rounded p-0.5 text-faint transition-colors hover:text-danger"
                      >
                        &times;
                      </button>
                    </span>
                  </div>
                  {item.body && <p className="mt-1 text-xs text-muted">{item.body}</p>}
                  {item.occurrences > 1 && (
                    <Badge tone="neutral" className="mt-1.5">
                      ×{item.occurrences}
                    </Badge>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function AccountMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const user = useAuthStore((s) => s.user);
  const { theme, toggleTheme } = useThemeStore();
  const logout = useLogout();
  const navigate = useNavigate();

  useEffect(() => {
    if (!open) return;
    const onClick = (event: MouseEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [open]);

  if (!user) return null;

  const initials = (user.full_name || user.username)
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('');

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-haspopup="menu"
        className="flex items-center gap-2 rounded-lg px-2 py-1.5 transition-colors hover:bg-surface-hover"
      >
        <span className="flex h-7 w-7 items-center justify-center rounded-full bg-accent-soft text-[0.6875rem] font-semibold text-accent">
          {initials || <UserIcon className="h-3.5 w-3.5" aria-hidden />}
        </span>
        <span className="hidden min-w-0 text-left sm:block">
          <span className="block truncate text-xs font-medium leading-tight">
            {user.full_name || user.username}
          </span>
          <span className="block truncate text-[0.625rem] capitalize leading-tight text-faint">
            {user.role}
          </span>
        </span>
        <ChevronDown className="hidden h-3.5 w-3.5 text-faint sm:block" aria-hidden />
      </button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 z-50 mt-2 w-56 overflow-hidden rounded-xl border border-subtle bg-surface-overlay py-1 shadow-[var(--shadow-overlay)]"
        >
          <div className="border-b border-subtle px-3 py-2.5">
            <p className="truncate text-xs font-medium">{user.full_name || user.username}</p>
            <p className="truncate text-[0.625rem] text-faint">{user.email}</p>
          </div>

          <button
            type="button"
            role="menuitem"
            onClick={() => {
              navigate('/settings');
              setOpen(false);
            }}
            className="flex w-full items-center gap-2.5 px-3 py-2 text-xs text-content transition-colors hover:bg-surface-hover"
          >
            <SettingsIcon className="h-3.5 w-3.5 text-faint" aria-hidden />
            Settings
          </button>

          <button
            type="button"
            role="menuitem"
            onClick={toggleTheme}
            className="flex w-full items-center gap-2.5 px-3 py-2 text-xs text-content transition-colors hover:bg-surface-hover"
          >
            {theme === 'dark' ? (
              <Sun className="h-3.5 w-3.5 text-faint" aria-hidden />
            ) : (
              <Moon className="h-3.5 w-3.5 text-faint" aria-hidden />
            )}
            {theme === 'dark' ? 'Light theme' : 'Dark theme'}
          </button>

          <div className="my-1 border-t border-subtle" />

          <button
            type="button"
            role="menuitem"
            onClick={() => logout.mutate(false)}
            className="flex w-full items-center gap-2.5 px-3 py-2 text-xs text-danger transition-colors hover:bg-danger-soft"
          >
            <LogOut className="h-3.5 w-3.5" aria-hidden />
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}

export function Topbar() {
  const title = usePageTitle();
  const { setMobileNavOpen, toggleCommandPalette } = useUiStore();

  return (
    <header className="sticky top-0 z-20 flex h-14 shrink-0 items-center gap-3 border-b border-subtle bg-canvas/85 px-4 backdrop-blur-md">
      <Button
        variant="ghost"
        size="icon"
        className="lg:hidden"
        onClick={() => setMobileNavOpen(true)}
        aria-label="Open navigation"
      >
        <Menu className="h-4 w-4" aria-hidden />
      </Button>

      <h1 className="truncate text-sm font-semibold">{title}</h1>

      <div className="ml-auto flex items-center gap-2">
        <LiveIndicator />
        <HealthPill />

        <button
          type="button"
          onClick={toggleCommandPalette}
          aria-label="Open command palette"
          className="hidden items-center gap-2 rounded-lg border border-subtle bg-surface-raised px-2.5 py-1.5 text-xs text-faint transition-colors hover:border-strong hover:text-muted md:flex"
        >
          Search
          <Kbd>⌘K</Kbd>
        </button>

        <NotificationsMenu />
        <AccountMenu />
      </div>
    </header>
  );
}
