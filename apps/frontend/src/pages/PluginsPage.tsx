// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useState } from 'react';
import { AlertTriangle, Package, Puzzle, ShieldAlert, Trash2 } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  KeyValue,
  Skeleton,
} from '@/components/ui';
import { PluginSettingsDrawer } from '@/components/plugins/PluginSettingsDrawer';
import { useDiscoverPlugins } from '@/hooks/use-control';
import { usePermission } from '@/hooks/use-auth';
import {
  useInstallPlugin,
  useMarketplace,
  usePluginRuntime,
  usePlugins,
  useRemovePlugin,
  useTogglePlugin,
} from '@/hooks/use-platform';
import { TabBar, TabPanel } from '@/components/ui/controls';
import { humanize } from '@/lib/utils';

const STATUS_TONE = {
  active: 'success',
  installed: 'neutral',
  disabled: 'neutral',
  error: 'danger',
  incompatible: 'warning',
  discovered: 'info',
} as const;

export default function PluginsPage() {
  const { can } = usePermission();
  const [tab, setTab] = useState<'installed' | 'marketplace' | 'discover'>('installed');
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  const [configuring, setConfiguring] = useState<string | null>(null);
  const { data: discovered } = useDiscoverPlugins();

  const { data: plugins, isLoading, isError, refetch } = usePlugins({ page_size: 50 });
  const { data: marketplace } = useMarketplace();
  const { data: runtime } = usePluginRuntime();

  const install = useInstallPlugin();
  const toggle = useTogglePlugin();
  const remove = useRemovePlugin();

  const canManage = can('plugin:manage');

  return (
    <div className="space-y-5">
      <PageHeader
        title="Plugins"
        description="Extend CyberForge with backend routes, dashboard widgets, pages, themes and lab templates."
      />

      {/* This is the single most important thing on the page. A user who
          installs a plugin should know exactly what they are granting. */}
      {canManage && (
        <div className="flex items-start gap-3 rounded-xl border border-warning/40 bg-warning-soft px-4 py-3">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />
          <div className="text-xs">
            <p className="font-medium text-warning">Plugins are trusted code</p>
            <p className="mt-1 text-muted">
              An enabled plugin runs inside the backend process with its full privileges — database,
              filesystem and network access. There is no sandbox. CyberForge confines plugin paths to
              the plugins directory and validates manifests before importing anything, but it cannot
              contain what a plugin does once loaded. Install plugins with the same care you would
              give a Python package added to your backend.
            </p>
          </div>
        </div>
      )}

      <TabBar
        idBase="plugins"
        active={tab}
        onChange={setTab}
        tabs={[
          { id: 'installed', label: 'Installed', badge: plugins?.meta.total ?? 0 },
          { id: 'marketplace', label: 'Marketplace', badge: marketplace?.total ?? 0 },
          { id: 'discover', label: 'On disk', badge: discovered?.length ?? 0 },
        ]}
      />

      {/* One panel, id following the selected tab — see ContainersPage. */}
      <TabPanel idBase="plugins" id={tab} className="space-y-5">
      {tab === 'installed' &&
        (isLoading ? (
          <Skeleton className="h-48" />
        ) : isError ? (
          <ErrorState title="Could not load plugins" onRetry={() => void refetch()} />
        ) : !plugins?.items.length ? (
          <Card>
            <EmptyState
              icon={<Puzzle className="h-6 w-6" />}
              title="No plugins installed"
              description="Drop a plugin directory into the plugins folder, then install it from the Marketplace tab."
            />
          </Card>
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">
            {plugins.items.map((plugin) => (
              <Card key={plugin.id}>
                <CardBody>
                  <div className="mb-2 flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <h3 className="truncate text-sm font-semibold">{plugin.name}</h3>
                        <Badge tone={STATUS_TONE[plugin.status] ?? 'neutral'} dot>
                          {plugin.status}
                        </Badge>
                      </div>
                      <p className="mt-0.5 font-mono text-[0.6875rem] text-faint">
                        {plugin.slug} · v{plugin.version}
                        {plugin.author && ` · ${plugin.author}`}
                      </p>
                    </div>
                  </div>

                  {plugin.description && <p className="text-xs text-muted">{plugin.description}</p>}

                  <div className="mt-2.5 flex flex-wrap gap-1">
                    {plugin.capabilities.map((capability) => (
                      <Badge key={capability} tone="neutral">
                        {humanize(capability)}
                      </Badge>
                    ))}
                  </div>

                  {plugin.load_error && (
                    <div className="mt-3 flex items-start gap-2 rounded-lg border border-danger/40 bg-danger-soft px-3 py-2">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-danger" aria-hidden />
                      <p className="text-[0.6875rem] text-danger">{plugin.load_error}</p>
                    </div>
                  )}

                  {plugin.mounted_routes && plugin.mounted_routes.length > 0 && (
                    <div className="mt-3">
                      <p className="mb-1 text-[0.625rem] uppercase tracking-wide text-faint">
                        Mounted routes
                      </p>
                      <div className="flex flex-wrap gap-1">
                        {plugin.mounted_routes.map((route) => (
                          <code
                            key={route}
                            className="rounded bg-surface-raised px-1.5 py-0.5 text-[0.625rem] text-muted"
                          >
                            /api/v1/plugins/{plugin.slug}
                            {route}
                          </code>
                        ))}
                      </div>
                    </div>
                  )}
                </CardBody>

                {canManage && (
                  <div className="flex items-center gap-2 border-t border-subtle px-5 py-3">
                    <Button
                      size="sm"
                      variant={plugin.enabled ? 'secondary' : 'primary'}
                      loading={toggle.isPending && toggle.variables?.pluginId === plugin.id}
                      onClick={() => toggle.mutate({ pluginId: plugin.id, enabled: !plugin.enabled })}
                    >
                      {plugin.enabled ? 'Disable' : 'Enable'}
                    </Button>
                    {can('plugin:manage') && (
                      <Button size="sm" variant="ghost" onClick={() => setConfiguring(plugin.id)}>
                        Configure
                      </Button>
                    )}
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      className="ml-auto"
                      aria-label={`Remove ${plugin.name}`}
                      onClick={() => setConfirmRemove(plugin.id)}
                    >
                      <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                    </Button>
                  </div>
                )}
              </Card>
            ))}
          </div>
        ))}

      {tab === 'discover' && (
        <Card>
          <CardHeader>
            <CardTitle>Plugins found on disk</CardTitle>
          </CardHeader>
          <CardBody className="p-0">
            {!discovered?.length ? (
              <EmptyState
                icon={<Package className="h-6 w-6" />}
                title="Nothing discovered"
                description="Drop a plugin directory into the plugins folder and it appears here, ready to register."
              />
            ) : (
              <ul className="divide-y divide-[var(--color-border-subtle)]">
                {discovered.map((entry) => (
                  <li key={entry.slug} className="flex items-center justify-between gap-3 px-5 py-3">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{entry.name}</p>
                      <p className="mt-0.5 font-mono text-[0.625rem] text-faint">
                        {entry.slug} · v{entry.version}
                      </p>
                    </div>
                    <Badge tone={plugins?.items.some((p) => p.slug === entry.slug) ? 'success' : 'neutral'}>
                      {plugins?.items.some((p) => p.slug === entry.slug) ? 'registered' : 'not registered'}
                    </Badge>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>
      )}

      {tab === 'marketplace' && (
        <>
          <Card>
            <CardBody className="flex items-start gap-3">
              <Package className="mt-0.5 h-4 w-4 shrink-0 text-faint" aria-hidden />
              <p className="text-xs text-muted">
                CyberForge is local-first: the marketplace lists plugin directories found on this
                machine and <strong>contacts no remote repository</strong>. To add a plugin, place its
                directory under the configured plugins folder and it will appear here.
              </p>
            </CardBody>
          </Card>

          {!marketplace?.entries.length ? (
            <Card>
              <EmptyState
                icon={<Package className="h-6 w-6" />}
                title="No plugins found on disk"
                description="Copy a plugin directory into the plugins folder — the bundled hello-cyberforge example is a good starting point."
              />
            </Card>
          ) : (
            <div className="grid gap-3 lg:grid-cols-2">
              {marketplace.entries.map((entry) => (
                <Card key={entry.slug}>
                  <CardBody>
                    <div className="mb-2 flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <h3 className="truncate text-sm font-semibold">{entry.name}</h3>
                        <p className="mt-0.5 font-mono text-[0.6875rem] text-faint">
                          {entry.slug} · v{entry.version}
                        </p>
                      </div>
                      {entry.installed && <Badge tone="success">installed</Badge>}
                    </div>
                    {entry.description && <p className="text-xs text-muted">{entry.description}</p>}
                    <div className="mt-2.5 flex flex-wrap gap-1">
                      {entry.capabilities.map((capability) => (
                        <Badge key={capability} tone="neutral">
                          {humanize(capability)}
                        </Badge>
                      ))}
                    </div>
                  </CardBody>
                  {canManage && !entry.installed && (
                    <div className="border-t border-subtle px-5 py-3">
                      <Button
                        size="sm"
                        variant="primary"
                        loading={install.isPending && install.variables?.directory === entry.slug}
                        onClick={() => install.mutate({ directory: entry.slug })}
                      >
                        Install
                      </Button>
                    </div>
                  )}
                </Card>
              ))}
            </div>
          )}
        </>
      )}
      </TabPanel>

      {runtime && (
        <Card>
          <CardHeader>
            <CardTitle>Runtime</CardTitle>
          </CardHeader>
          <CardBody>
            <dl className="grid gap-x-8 sm:grid-cols-2 lg:grid-cols-4">
              <KeyValue label="Plugin API">{runtime.api_version}</KeyValue>
              <KeyValue label="Loaded">{runtime.loaded.length}</KeyValue>
              <KeyValue label="Widgets">{runtime.widgets.length}</KeyValue>
              <KeyValue label="Pages">{runtime.pages.length}</KeyValue>
            </dl>
            {Object.keys(runtime.failed).length > 0 && (
              <div className="mt-3 space-y-1.5">
                {Object.entries(runtime.failed).map(([slug, message]) => (
                  <p key={slug} className="text-[0.6875rem] text-danger">
                    <strong>{slug}</strong>: {message}
                  </p>
                ))}
              </div>
            )}
          </CardBody>
        </Card>
      )}

      <PluginSettingsDrawer pluginId={configuring} onClose={() => setConfiguring(null)} />

      <ConfirmDialog
        open={confirmRemove !== null}
        onClose={() => setConfirmRemove(null)}
        onConfirm={() => {
          if (confirmRemove) remove.mutate(confirmRemove);
          setConfirmRemove(null);
        }}
        title="Remove this plugin?"
        description="The plugin is unregistered and any lab templates it contributed are removed. Its files on disk are left in place, so it can be reinstalled."
        confirmLabel="Remove"
        destructive
        loading={remove.isPending}
      />
    </div>
  );
}
