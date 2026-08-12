// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Route table.
 *
 * Every page except the login screen is lazily loaded, so the initial bundle
 * carries the shell and the dashboard rather than the whole application.
 */

import { lazy } from 'react';
import { createBrowserRouter, Navigate } from 'react-router-dom';

import { AppLayout } from '@/components/layout/AppLayout';
import { RouteError } from '@/components/layout/RouteError';
import { RequireAuth, RequirePermission } from '@/components/layout/ProtectedRoute';
import LoginPage from '@/pages/LoginPage';

const DashboardPage = lazy(() => import('@/pages/DashboardPage'));
const LabsPage = lazy(() => import('@/pages/LabsPage'));
const LabDetailPage = lazy(() => import('@/pages/LabDetailPage'));
const TemplatesPage = lazy(() => import('@/pages/TemplatesPage'));
const ChallengesPage = lazy(() => import('@/pages/ChallengesPage'));
const ContainersPage = lazy(() => import('@/pages/ContainersPage'));
const ContainerDetailPage = lazy(() => import('@/pages/ContainerDetailPage'));
const NetworksPage = lazy(() => import('@/pages/NetworksPage'));
const StoragePage = lazy(() => import('@/pages/StoragePage'));
const ReportsPage = lazy(() => import('@/pages/ReportsPage'));
const PluginsPage = lazy(() => import('@/pages/PluginsPage'));
const UsersPage = lazy(() => import('@/pages/UsersPage'));
const SettingsPage = lazy(() => import('@/pages/SettingsPage'));
const ActivityPage = lazy(() => import('@/pages/ActivityPage'));
const EngagementsPage = lazy(() => import('@/pages/EngagementsPage'));
const EngagementDetailPage = lazy(() => import('@/pages/EngagementDetailPage'));
const SecurityPage = lazy(() => import('@/pages/SecurityPage'));
const OperationsPage = lazy(() => import('@/pages/OperationsPage'));
const NotFoundPage = lazy(() => import('@/pages/NotFoundPage'));

export const router = createBrowserRouter([
  {
    path: '/login',
    element: <LoginPage />,
  },
  {
    path: '/',
    element: (
      <RequireAuth>
        <AppLayout />
      </RequireAuth>
    ),
    // `RouteError`, not `ErrorBoundary`: a router error is raised outside the
    // rendered subtree, so an error boundary can never catch it and only
    // `useRouteError` can see it.
    errorElement: <RouteError />,
    children: [
      { index: true, element: <DashboardPage /> },

      { path: 'labs', element: <LabsPage /> },
      { path: 'labs/:labId', element: <LabDetailPage /> },

      {
        path: 'challenges',
        element: (
          <RequirePermission permission="challenge:play">
            <ChallengesPage />
          </RequirePermission>
        ),
      },

      {
        path: 'templates',
        element: (
          <RequirePermission permission="template:read">
            <TemplatesPage />
          </RequirePermission>
        ),
      },

      {
        path: 'containers',
        element: (
          <RequirePermission permission="container:read">
            <ContainersPage />
          </RequirePermission>
        ),
      },
      {
        path: 'containers/:containerId',
        element: (
          <RequirePermission permission="container:read">
            <ContainerDetailPage />
          </RequirePermission>
        ),
      },

      {
        path: 'networks',
        element: (
          <RequirePermission permission="network:read">
            <NetworksPage />
          </RequirePermission>
        ),
      },

      {
        path: 'storage',
        element: (
          <RequirePermission permission="storage:read">
            <StoragePage />
          </RequirePermission>
        ),
      },

      {
        path: 'engagements',
        element: (
          <RequirePermission permission="engagement:read">
            <EngagementsPage />
          </RequirePermission>
        ),
      },
      {
        path: 'engagements/:engagementId',
        element: (
          <RequirePermission permission="engagement:read">
            <EngagementDetailPage />
          </RequirePermission>
        ),
      },

      {
        path: 'reports',
        element: (
          <RequirePermission permission="report:read">
            <ReportsPage />
          </RequirePermission>
        ),
      },

      {
        path: 'plugins',
        element: (
          <RequirePermission permission="plugin:read">
            <PluginsPage />
          </RequirePermission>
        ),
      },

      {
        path: 'users',
        element: (
          <RequirePermission permission="user:read">
            <UsersPage />
          </RequirePermission>
        ),
      },

      {
        path: 'activity',
        element: (
          <RequirePermission permission="audit:read">
            <ActivityPage />
          </RequirePermission>
        ),
      },

      {
        path: 'operations',
        element: (
          <RequirePermission permission="job:read">
            <OperationsPage />
          </RequirePermission>
        ),
      },

      // No permission gate: every authenticated user manages their own second
      // factor here. The platform-wide panels inside are individually gated.
      { path: 'security', element: <SecurityPage /> },

      { path: 'settings', element: <SettingsPage /> },

      // Legacy alias — the dashboard used to live here.
      { path: 'dashboard', element: <Navigate to="/" replace /> },

      { path: '*', element: <NotFoundPage /> },
    ],
  },
]);
