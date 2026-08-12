// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Navigation definition.
 *
 * Single source of truth for the sidebar, the command palette and breadcrumbs.
 * Each entry declares the permission it needs, so a user without `user:read`
 * never sees the Users item rather than seeing it and getting a 403.
 */

import {
  Activity,
  Boxes,
  Container,
  Crosshair,
  FileText,
  Flag,
  FlaskConical,
  HardDrive,
  LayoutDashboard,
  ListChecks,
  type LucideIcon,
  Network,
  Puzzle,
  Settings,
  ShieldCheck,
  Users,
} from 'lucide-react';

export interface NavItem {
  label: string;
  path: string;
  icon: LucideIcon;
  /** Required permission. Omitted means "any authenticated user". */
  permission?: string;
  /** Match child routes for active styling (e.g. /labs/:id under /labs). */
  matchPrefix?: boolean;
  description: string;
}

export interface NavSection {
  id: string;
  label: string;
  items: NavItem[];
}

export const NAV_SECTIONS: NavSection[] = [
  {
    id: 'overview',
    label: 'Overview',
    items: [
      {
        label: 'Dashboard',
        path: '/',
        icon: LayoutDashboard,
        description: 'System status, running labs and recent activity',
      },
      {
        label: 'Activity',
        path: '/activity',
        icon: Activity,
        permission: 'audit:read',
        description: 'Audit trail and platform events',
      },
    ],
  },
  {
    id: 'labs',
    label: 'Laboratory',
    items: [
      {
        label: 'Labs',
        path: '/labs',
        icon: FlaskConical,
        matchPrefix: true,
        description: 'Create, configure and run cybersecurity labs',
      },
      {
        label: 'Templates',
        path: '/templates',
        icon: Boxes,
        permission: 'template:read',
        description: 'Reusable lab blueprints',
      },
      {
        label: 'Challenges',
        path: '/challenges',
        icon: Flag,
        permission: 'challenge:play',
        description: 'CTF challenges, flags and the scoreboard',
      },
    ],
  },
  {
    id: 'infrastructure',
    label: 'Infrastructure',
    items: [
      {
        label: 'Containers',
        path: '/containers',
        icon: Container,
        matchPrefix: true,
        permission: 'container:read',
        description: 'Docker containers, images and volumes',
      },
      {
        label: 'Networks',
        path: '/networks',
        icon: Network,
        matchPrefix: true,
        permission: 'network:read',
        description: 'Virtual networks, firewall rules and topology',
      },
      {
        label: 'Storage',
        path: '/storage',
        icon: HardDrive,
        permission: 'storage:read',
        description: 'Snapshots, exports, backups and uploads',
      },
    ],
  },
  {
    id: 'assessment',
    label: 'Assessment',
    items: [
      {
        label: 'Engagements',
        path: '/engagements',
        icon: Crosshair,
        matchPrefix: true,
        permission: 'engagement:read',
        description: 'Scoped assessments, findings, evidence and reports',
      },
    ],
  },
  {
    id: 'platform',
    label: 'Platform',
    items: [
      {
        label: 'Reports',
        path: '/reports',
        icon: FileText,
        matchPrefix: true,
        permission: 'report:read',
        description: 'Generate Markdown, HTML and JSON reports',
      },
      {
        label: 'Plugins',
        path: '/plugins',
        icon: Puzzle,
        matchPrefix: true,
        permission: 'plugin:read',
        description: 'Extend CyberForge with plugins',
      },
      {
        label: 'Operations',
        path: '/operations',
        icon: ListChecks,
        permission: 'job:read',
        description: 'Background jobs and container-image vulnerability scans',
      },
      {
        label: 'Users',
        path: '/users',
        icon: Users,
        permission: 'user:read',
        description: 'Accounts, roles and permissions',
      },
      {
        label: 'Security',
        path: '/security',
        icon: ShieldCheck,
        description: 'Two-factor authentication, quotas, teams, webhooks and audit integrity',
      },
      {
        label: 'Settings',
        path: '/settings',
        icon: Settings,
        description: 'Profile, appearance, sessions and system configuration',
      },
    ],
  },
];

/** Flat list of every nav item, used by the command palette. */
export const ALL_NAV_ITEMS: NavItem[] = NAV_SECTIONS.flatMap((section) => section.items);

export const SECURITY_ICON = ShieldCheck;

/** True when `path` should be highlighted for the current location. */
export function isNavItemActive(item: NavItem, pathname: string): boolean {
  if (item.path === '/') return pathname === '/';
  if (item.matchPrefix) return pathname === item.path || pathname.startsWith(`${item.path}/`);
  return pathname === item.path;
}
