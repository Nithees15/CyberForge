// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Centralised TanStack Query key factory (ADR-0014).
 *
 * Every query key in the application is spelled exactly once, here. That is what
 * makes invalidation reliable: a mutation invalidates `queryKeys.labs.all` and
 * every lab list, detail and snapshot query underneath it refetches, without
 * anyone having to remember the shape of a key written in another file.
 *
 * Keys are hierarchical — `['labs']` ⊃ `['labs','list',…]` ⊃ `['labs','detail',id]` —
 * so a broad invalidation cascades and a narrow one does not.
 */

export const queryKeys = {
  auth: {
    all: ['auth'] as const,
    me: () => [...queryKeys.auth.all, 'me'] as const,
    sessions: () => [...queryKeys.auth.all, 'sessions'] as const,
    permissions: () => [...queryKeys.auth.all, 'permissions'] as const,
    roles: () => [...queryKeys.auth.all, 'roles'] as const,
  },

  dashboard: {
    all: ['dashboard'] as const,
    summary: () => [...queryKeys.dashboard.all, 'summary'] as const,
  },

  labs: {
    all: ['labs'] as const,
    lists: () => [...queryKeys.labs.all, 'list'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.labs.lists(), filters] as const,
    details: () => [...queryKeys.labs.all, 'detail'] as const,
    detail: (id: string) => [...queryKeys.labs.details(), id] as const,
    stats: () => [...queryKeys.labs.all, 'stats'] as const,
    stateMachine: () => [...queryKeys.labs.all, 'state-machine'] as const,
    tags: () => [...queryKeys.labs.all, 'tags'] as const,
    snapshots: (labId: string) => [...queryKeys.labs.detail(labId), 'snapshots'] as const,
    templates: (filters?: Record<string, unknown>) =>
      [...queryKeys.labs.all, 'templates', filters ?? {}] as const,
    template: (id: string) => [...queryKeys.labs.all, 'template', id] as const,
    attackCoverage: () => [...queryKeys.labs.all, 'attack-coverage'] as const,
  },

  containers: {
    all: ['containers'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.containers.all, 'list', filters] as const,
    detail: (id: string) => [...queryKeys.containers.all, 'detail', id] as const,
    logs: (id: string, tail: number) => [...queryKeys.containers.all, 'logs', id, tail] as const,
    stats: (id: string) => [...queryKeys.containers.all, 'stats', id] as const,
  },

  docker: {
    all: ['docker'] as const,
    info: () => [...queryKeys.docker.all, 'info'] as const,
    images: () => [...queryKeys.docker.all, 'images'] as const,
    volumes: (managedOnly: boolean) => [...queryKeys.docker.all, 'volumes', managedOnly] as const,
    search: (query: string) => [...queryKeys.docker.all, 'search', query] as const,
    tags: (repository: string) => [...queryKeys.docker.all, 'tags', repository] as const,
    builds: () => [...queryKeys.docker.all, 'builds'] as const,
    build: (id: string) => [...queryKeys.docker.all, 'build', id] as const,
  },

  challenges: {
    all: ['challenges'] as const,
    list: (eventId?: string) => [...queryKeys.challenges.all, 'list', eventId ?? 'all'] as const,
    hints: (challengeId: string) => [...queryKeys.challenges.all, 'hints', challengeId] as const,
    scoreboard: (eventId?: string) =>
      [...queryKeys.challenges.all, 'scoreboard', eventId ?? 'all'] as const,
    events: () => [...queryKeys.challenges.all, 'events'] as const,
  },

  workbench: {
    all: ['workbench'] as const,
    saved: (labId?: string) => [...queryKeys.workbench.all, 'saved', labId ?? 'all'] as const,
    payloads: (category?: string) =>
      [...queryKeys.workbench.all, 'payloads', category ?? 'all'] as const,
    exposures: (labId: string) => [...queryKeys.workbench.all, 'exposures', labId] as const,
  },

  networks: {
    all: ['networks'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.networks.all, 'list', filters] as const,
    detail: (id: string) => [...queryKeys.networks.all, 'detail', id] as const,
    topology: (labId?: string) => [...queryKeys.networks.all, 'topology', labId ?? 'all'] as const,
    rules: (id: string) => [...queryKeys.networks.detail(id), 'rules'] as const,
    effectiveRules: (id: string) => [...queryKeys.networks.detail(id), 'effective-rules'] as const,
  },

  storage: {
    all: ['storage'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.storage.all, 'list', filters] as const,
    usage: () => [...queryKeys.storage.all, 'usage'] as const,
    status: () => [...queryKeys.storage.all, 'status'] as const,
  },

  reports: {
    all: ['reports'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.reports.all, 'list', filters] as const,
    detail: (id: string) => [...queryKeys.reports.all, 'detail', id] as const,
  },

  plugins: {
    all: ['plugins'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.plugins.all, 'list', filters] as const,
    detail: (id: string) => [...queryKeys.plugins.all, 'detail', id] as const,
    runtime: () => [...queryKeys.plugins.all, 'runtime'] as const,
    discover: () => [...queryKeys.plugins.all, 'discover'] as const,
    marketplace: () => [...queryKeys.plugins.all, 'marketplace'] as const,
  },

  users: {
    all: ['users'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.users.all, 'list', filters] as const,
    detail: (id: string) => [...queryKeys.users.all, 'detail', id] as const,
    stats: () => [...queryKeys.users.all, 'stats'] as const,
    apiKeys: () => [...queryKeys.users.all, 'api-keys'] as const,
  },

  system: {
    all: ['system'] as const,
    info: () => [...queryKeys.system.all, 'info'] as const,
    resources: () => [...queryKeys.system.all, 'resources'] as const,
    availability: () => [...queryKeys.system.all, 'availability'] as const,
    history: (hours: number) => [...queryKeys.system.all, 'history', hours] as const,
    settings: (category?: string) => [...queryKeys.system.all, 'settings', category ?? 'all'] as const,
    updates: () => [...queryKeys.system.all, 'updates'] as const,
    health: () => [...queryKeys.system.all, 'health'] as const,
    sessionPolicy: () => [...queryKeys.system.all, 'session-policy'] as const,
  },

  notifications: {
    all: ['notifications'] as const,
    list: (unreadOnly: boolean) => [...queryKeys.notifications.all, 'list', unreadOnly] as const,
    unreadCount: () => [...queryKeys.notifications.all, 'unread-count'] as const,
  },

  audit: {
    all: ['audit'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.audit.all, 'list', filters] as const,
    stats: () => [...queryKeys.audit.all, 'stats'] as const,
    chain: () => [...queryKeys.audit.all, 'chain'] as const,
  },

  // ------------------------------------------------------------- enterprise

  engagements: {
    all: ['engagements'] as const,
    lists: () => [...queryKeys.engagements.all, 'list'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.engagements.lists(), filters] as const,
    details: () => [...queryKeys.engagements.all, 'detail'] as const,
    detail: (id: string) => [...queryKeys.engagements.details(), id] as const,
    statistics: (id: string) => [...queryKeys.engagements.detail(id), 'statistics'] as const,
    // Deliberately `[…, id, 'findings', filters]` rather than nested under
    // `detail`, so the finding list can be invalidated without refetching the
    // engagement itself.
    findings: (id: string, filters: Record<string, unknown>) =>
      [...queryKeys.engagements.all, id, 'findings', filters] as const,
  },

  findings: {
    all: ['findings'] as const,
    detail: (id: string) => [...queryKeys.findings.all, 'detail', id] as const,
    templates: (category?: string) =>
      [...queryKeys.findings.all, 'templates', category ?? 'all'] as const,
  },

  mfa: {
    all: ['mfa'] as const,
    status: () => [...queryKeys.mfa.all, 'status'] as const,
  },

  sso: {
    all: ['sso'] as const,
    providers: () => [...queryKeys.sso.all, 'providers'] as const,
    identityProviders: () => [...queryKeys.sso.all, 'identity-providers'] as const,
  },

  teams: {
    all: ['teams'] as const,
    list: () => [...queryKeys.teams.all, 'list'] as const,
    members: (id: string) => [...queryKeys.teams.all, id, 'members'] as const,
  },

  quotas: {
    all: ['quotas'] as const,
    me: () => [...queryKeys.quotas.all, 'me'] as const,
    user: (id: string) => [...queryKeys.quotas.all, 'user', id] as const,
  },

  roles: {
    all: ['roles'] as const,
    custom: () => [...queryKeys.roles.all, 'custom'] as const,
    effective: (userId: string) => [...queryKeys.roles.all, 'effective', userId] as const,
  },

  webhooks: {
    all: ['webhooks'] as const,
    list: () => [...queryKeys.webhooks.all, 'list'] as const,
    events: () => [...queryKeys.webhooks.all, 'events'] as const,
    deliveries: (id: string) => [...queryKeys.webhooks.all, id, 'deliveries'] as const,
  },

  jobs: {
    all: ['jobs'] as const,
    list: (filters: Record<string, unknown>) => [...queryKeys.jobs.all, 'list', filters] as const,
    stats: () => [...queryKeys.jobs.all, 'stats'] as const,
  },

  scans: {
    all: ['scans'] as const,
    list: (reference?: string) => [...queryKeys.scans.all, 'list', reference ?? 'all'] as const,
  },

  ai: {
    all: ['ai'] as const,
    status: () => [...queryKeys.ai.all, 'status'] as const,
  },
} as const;
