// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Plugin configuration and updates.
 *
 * Settings are free-form per plugin, so they are edited as JSON rather than a
 * generated form: a plugin declares its own schema and the host has no way to
 * render a faithful form for something it has never seen.
 */

import { useEffect, useState } from 'react';
import { Download, RefreshCw } from 'lucide-react';

import { Badge, Button, KeyValue, Skeleton } from '@/components/ui';
import { Drawer } from '@/components/ui/controls';
import {
  useCheckPluginUpdate,
  usePlugin,
  useUpdatePlugin,
  useUpdatePluginSettings,
} from '@/hooks/use-control';
import { formatRelativeTime } from '@/lib/utils';

export function PluginSettingsDrawer({
  pluginId,
  onClose,
}: {
  pluginId: string | null;
  onClose: () => void;
}) {
  const { data: plugin, isLoading } = usePlugin(pluginId ?? undefined);
  const saveSettings = useUpdatePluginSettings(pluginId ?? '');
  const checkUpdate = useCheckPluginUpdate();
  const applyUpdate = useUpdatePlugin();

  const [draft, setDraft] = useState('{}');
  const [error, setError] = useState<string | null>(null);

  const original = JSON.stringify(plugin?.settings ?? {}, null, 2);
  useEffect(() => setDraft(original), [original]);

  if (!pluginId) return null;

  const save = () => {
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(draft) as Record<string, unknown>;
    } catch {
      setError('Not valid JSON.');
      return;
    }
    setError(null);
    saveSettings.mutate(parsed);
  };

  return (
    <Drawer
      open
      onClose={onClose}
      width="lg"
      title={plugin?.name ?? 'Loading…'}
      description={plugin?.description ?? undefined}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
          <Button
            variant="primary"
            disabled={draft === original}
            loading={saveSettings.isPending}
            onClick={save}
          >
            Save settings
          </Button>
        </>
      }
    >
      {isLoading || !plugin ? (
        <Skeleton className="h-40" />
      ) : (
        <div className="space-y-5">
          <div className="flex flex-wrap gap-2">
            <Badge tone={plugin.enabled ? 'success' : 'neutral'} dot>
              {plugin.enabled ? 'enabled' : 'disabled'}
            </Badge>
            <Badge tone="neutral">v{plugin.version}</Badge>
            {plugin.has_update && <Badge tone="warning">update available</Badge>}
          </div>

          <dl>
            <KeyValue label="Slug">{plugin.slug}</KeyValue>
            <KeyValue label="Author">{plugin.author ?? '—'}</KeyValue>
            <KeyValue label="Installed">{formatRelativeTime(plugin.created_at)}</KeyValue>
          </dl>

          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              leftIcon={<RefreshCw className="h-3.5 w-3.5" />}
              loading={checkUpdate.isPending}
              onClick={() => checkUpdate.mutate(plugin.id)}
            >
              Check for updates
            </Button>
            {plugin.has_update && (
              <Button
                size="sm"
                variant="primary"
                leftIcon={<Download className="h-3.5 w-3.5" />}
                loading={applyUpdate.isPending}
                onClick={() => applyUpdate.mutate(plugin.id)}
              >
                Update
              </Button>
            )}
          </div>

          <div>
            <p className="mb-1.5 text-xs font-medium text-muted">Settings</p>
            <p className="mb-2 text-xs text-faint">
              Edited as JSON — each plugin defines its own shape, so the host cannot render a
              form for it.
            </p>
            <textarea
              aria-label="Plugin settings JSON"
              rows={12}
              spellCheck={false}
              className="w-full rounded-lg border border-subtle bg-surface-hover p-3 font-mono text-xs"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
            />
            {error && <p className="mt-1 text-xs text-danger">{error}</p>}
          </div>
        </div>
      )}
    </Drawer>
  );
}
