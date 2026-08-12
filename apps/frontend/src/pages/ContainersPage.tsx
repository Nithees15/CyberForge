// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Container as ContainerIcon,
  Cpu,
  Download,
  Hammer,
  HardDrive,
  Layers,
  Play,
  RotateCcw,
  Square,
  Trash2,
} from 'lucide-react';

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
  Input,
  KeyValue,
  Skeleton,
  Tooltip,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useDeleteImage, useDeleteVolume, usePrune, usePullImage } from '@/hooks/use-control';
import {
  useContainerAction,
  useContainers,
  useDockerInfo,
  useImages,
  useRemoveContainer,
  useVolumes,
} from '@/hooks/use-platform';
import { TabBar, TabPanel } from '@/components/ui/controls';
import { ImageBuildDrawer } from '@/components/containers/ImageBuildDrawer';
import { formatBytes, formatRelativeTime } from '@/lib/utils';

/**
 * Shown when the engine is unreachable.
 *
 * "Docker is unavailable" is a first-class, expected state (ADR-0008) — the page
 * explains it and what to do, rather than rendering an error or an empty table
 * that implies there is nothing running.
 */
function DockerUnavailable({ error }: { error: string | null }) {
  return (
    <Card>
      <EmptyState
        icon={<ContainerIcon className="h-6 w-6" />}
        title="The Docker engine is not reachable"
        description={
          error ??
          'CyberForge runs without Docker, but container and lab-runtime features need it. Start Docker and this page will populate.'
        }
        action={
          <div className="max-w-md rounded-lg border border-subtle bg-surface-raised px-4 py-3 text-left">
            <p className="mb-1.5 text-xs font-medium">Common causes</p>
            <ul className="list-inside list-disc space-y-1 text-xs text-muted">
              <li>Docker Desktop or the Docker daemon is not running</li>
              <li>
                The socket is not mounted into the backend container — check the{' '}
                <code className="text-faint">/var/run/docker.sock</code> bind mount
              </li>
              <li>
                <code className="text-faint">CYBERFORGE_DOCKER_ENABLED</code> is set to false
              </li>
            </ul>
          </div>
        }
      />
    </Card>
  );
}

type Tab = 'containers' | 'images' | 'volumes';

export default function ContainersPage() {
  const [tab, setTab] = useState<Tab>('containers');
  const [showAll, setShowAll] = useState(true);
  const [managedOnly, setManagedOnly] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  const [pullRef, setPullRef] = useState('');
  const [confirmImage, setConfirmImage] = useState<{ id: string; label: string } | null>(null);
  const [confirmVolume, setConfirmVolume] = useState<string | null>(null);
  const [buildOpen, setBuildOpen] = useState(false);
  const [confirmPrune, setConfirmPrune] = useState<
    'containers' | 'images' | 'volumes' | 'networks' | null
  >(null);

  const pullImage = usePullImage();
  const deleteImage = useDeleteImage();
  const deleteVolume = useDeleteVolume();
  const prune = usePrune();

  const { can } = usePermission();
  const { data: dockerInfo, isLoading: infoLoading, isError: infoError } = useDockerInfo();
  const { data: containers, isLoading, isError, refetch } = useContainers({
    all: showAll,
    managed_only: managedOnly,
  });
  const { data: images } = useImages();
  const { data: volumes } = useVolumes();

  const action = useContainerAction();
  const removeContainer = useRemoveContainer();

  if (infoLoading) {
    return <Skeleton className="h-64" />;
  }

  // `isError` matters as much as `available: false`. The guard used to be
  // `dockerInfo && !dockerInfo.available`, so when the request itself failed
  // `dockerInfo` was undefined, the check fell through, and the page rendered
  // its full chrome reading "Containers 0 / Images 0 / Volumes 0" — stating
  // confidently that nothing is running when the truth is that we do not know.
  if (infoError || (dockerInfo && !dockerInfo.available)) {
    return (
      <div>
        <PageHeader title="Containers" description="Docker containers, images and volumes." />
        <DockerUnavailable
          error={
            dockerInfo?.server_error ??
            'The engine status could not be read, so container, image and volume counts are unknown.'
          }
        />
      </div>
    );
  }

  const tabs: Array<{ id: Tab; label: string; count: number }> = [
    { id: 'containers', label: 'Containers', count: containers?.length ?? 0 },
    { id: 'images', label: 'Images', count: images?.length ?? 0 },
    { id: 'volumes', label: 'Volumes', count: volumes?.length ?? 0 },
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Containers"
        description={
          dockerInfo
            ? `Docker ${dockerInfo.version ?? ''} · ${dockerInfo.containers_running} running of ${dockerInfo.containers_total}`
            : 'Docker containers, images and volumes.'
        }
      />

      <TabBar
        idBase="containers"
        active={tab}
        onChange={setTab}
        tabs={tabs.map((entry) => ({ id: entry.id, label: entry.label, badge: entry.count }))}
      />

      {/* One panel element, whose id follows the selected tab — only one of the
          three blocks below renders at a time, so `aria-controls` on each tab
          always resolves to something that exists. */}
      <TabPanel idBase="containers" id={tab} className="space-y-5">
      {tab === 'containers' && (
        <>
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant={showAll ? 'primary' : 'secondary'}
              onClick={() => setShowAll((value) => !value)}
              aria-pressed={showAll}
            >
              Include stopped
            </Button>
            <Button
              size="sm"
              variant={managedOnly ? 'primary' : 'secondary'}
              onClick={() => setManagedOnly((value) => !value)}
              aria-pressed={managedOnly}
            >
              CyberForge only
            </Button>
          </div>

          {isLoading ? (
            <Skeleton className="h-64" />
          ) : isError ? (
            <ErrorState title="Could not load containers" onRetry={() => void refetch()} />
          ) : !containers?.length ? (
            <Card>
              <EmptyState
                icon={<ContainerIcon className="h-6 w-6" />}
                title="No containers"
                description={
                  managedOnly
                    ? 'No CyberForge-managed containers are present. Start a lab to create some.'
                    : 'Nothing is running on this Docker host.'
                }
              />
            </Card>
          ) : (
            <Card>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-subtle text-[0.625rem] uppercase tracking-wide text-faint">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">Name</th>
                      <th className="px-4 py-2.5 font-medium">Image</th>
                      <th className="px-4 py-2.5 font-medium">State</th>
                      <th className="px-4 py-2.5 font-medium">Lab</th>
                      <th className="px-4 py-2.5 font-medium">Ports</th>
                      <th className="px-4 py-2.5 font-medium">Created</th>
                      <th className="px-4 py-2.5" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--color-border-subtle)]">
                    {containers.map((container) => (
                      <tr key={container.id} className="transition-colors hover:bg-surface-hover">
                        <td className="max-w-48 truncate px-4 py-2.5 font-medium">
                          <Link to={`/containers/${container.id}`} className="hover:text-accent">
                            {container.name}
                          </Link>
                          <span className="ml-1.5 font-mono text-[0.625rem] text-faint">
                            {container.short_id}
                          </span>
                        </td>
                        <td className="max-w-48 truncate px-4 py-2.5 font-mono text-[0.6875rem] text-muted">
                          {container.image}
                        </td>
                        <td className="px-4 py-2.5">
                          <Badge
                            tone={
                              container.state === 'running'
                                ? 'success'
                                : container.state === 'paused'
                                  ? 'info'
                                  : container.state === 'dead'
                                    ? 'danger'
                                    : 'neutral'
                            }
                            dot
                          >
                            {container.state}
                          </Badge>
                        </td>
                        <td className="px-4 py-2.5">
                          {container.lab_id ? (
                            <Link to={`/labs/${container.lab_id}`} className="text-accent hover:underline">
                              {container.lab_name ?? 'lab'}
                            </Link>
                          ) : (
                            <span className="text-faint">—</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-muted">
                          {container.ports.length
                            ? container.ports
                                .map((p) => (p.host_port ? `${p.host_port}→${p.container_port}` : `${p.container_port}`))
                                .join(', ')
                            : '—'}
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-faint">
                          {formatRelativeTime(container.created_at)}
                        </td>
                        <td className="px-4 py-2.5">
                          {can('container:control') && (
                            <div className="flex justify-end gap-1">
                              {container.state === 'running' ? (
                                <>
                                  <Tooltip label="Stop">
                                    <Button
                                      size="icon-sm"
                                      variant="ghost"
                                      aria-label={`Stop ${container.name}`}
                                      onClick={() =>
                                        action.mutate({ containerId: container.id, action: 'stop' })
                                      }
                                    >
                                      <Square className="h-3.5 w-3.5" aria-hidden />
                                    </Button>
                                  </Tooltip>
                                  <Tooltip label="Restart">
                                    <Button
                                      size="icon-sm"
                                      variant="ghost"
                                      aria-label={`Restart ${container.name}`}
                                      onClick={() =>
                                        action.mutate({ containerId: container.id, action: 'restart' })
                                      }
                                    >
                                      <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                                    </Button>
                                  </Tooltip>
                                </>
                              ) : (
                                <Tooltip label="Start">
                                  <Button
                                    size="icon-sm"
                                    variant="ghost"
                                    aria-label={`Start ${container.name}`}
                                    onClick={() =>
                                      action.mutate({ containerId: container.id, action: 'start' })
                                    }
                                  >
                                    <Play className="h-3.5 w-3.5" aria-hidden />
                                  </Button>
                                </Tooltip>
                              )}
                              <Tooltip label="Remove">
                                <Button
                                  size="icon-sm"
                                  variant="ghost"
                                  aria-label={`Remove ${container.name}`}
                                  onClick={() => setConfirmRemove(container.id)}
                                >
                                  <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                                </Button>
                              </Tooltip>
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}
        </>
      )}

      {tab === 'images' && (
        <Card>
          <CardHeader>
            <CardTitle>Images</CardTitle>
            <div className="flex gap-1.5">
              {/* `image:build` rather than `image:write`: pulling runs nothing,
                  building executes arbitrary code as root on the host. */}
              {can('image:build') && (
                <Button
                  size="sm"
                  variant="secondary"
                  leftIcon={<Hammer className="h-3.5 w-3.5" />}
                  onClick={() => setBuildOpen(true)}
                >
                  Build an image
                </Button>
              )}
              {can('image:write') && (
                <Button
                  size="sm"
                  variant="ghost"
                  leftIcon={<Trash2 className="h-3.5 w-3.5" />}
                  onClick={() => setConfirmPrune('images')}
                >
                  Prune unused
                </Button>
              )}
            </div>
          </CardHeader>

          {can('image:write') && (
            <CardBody className="border-b border-subtle">
              <form
                className="flex gap-2"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (!pullRef.trim()) return;
                  pullImage.mutate(pullRef.trim(), { onSuccess: () => setPullRef('') });
                }}
              >
                <Input
                  aria-label="Image reference to pull"
                  className="flex-1 font-mono text-xs"
                  placeholder="nginx:1.27-alpine"
                  value={pullRef}
                  onChange={(event) => setPullRef(event.target.value)}
                />
                <Button
                  type="submit"
                  variant="primary"
                  loading={pullImage.isPending}
                  leftIcon={<Download className="h-4 w-4" />}
                >
                  Pull
                </Button>
              </form>
              <p className="mt-2 text-xs text-faint">
                A large image takes a while, and the request stays open until the engine finishes.
              </p>
            </CardBody>
          )}

          <CardBody className="p-0">
            {!images?.length ? (
              <EmptyState icon={<Layers className="h-6 w-6" />} title="No images" />
            ) : (
              <ul className="divide-y divide-[var(--color-border-subtle)]">
                {images.map((image) => (
                  <li key={image.id} className="flex items-center justify-between gap-3 px-5 py-3">
                    <div className="min-w-0">
                      <p className="truncate font-mono text-xs">
                        {image.tags[0] ?? `<untagged> ${image.short_id}`}
                      </p>
                      <p className="mt-0.5 text-[0.625rem] text-faint">
                        {formatBytes(image.size_bytes)} · {image.architecture ?? '—'}/{image.os ?? '—'}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {image.in_use && <Badge tone="success">in use</Badge>}
                      {can('image:write') && !image.in_use && (
                        <button
                          type="button"
                          aria-label={`Remove ${image.tags[0] ?? image.short_id}`}
                          onClick={() =>
                            setConfirmImage({
                              id: image.tags[0] ?? image.id,
                              label: image.tags[0] ?? image.short_id,
                            })
                          }
                          className="rounded p-1.5 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>
      )}

      {tab === 'volumes' && (
        <Card>
          <CardHeader>
            <CardTitle>Volumes</CardTitle>
            {can('volume:write') && (
              <Button
                size="sm"
                variant="ghost"
                leftIcon={<Trash2 className="h-3.5 w-3.5" />}
                onClick={() => setConfirmPrune('volumes')}
              >
                Prune unused
              </Button>
            )}
          </CardHeader>
          <CardBody className="p-0">
            {!volumes?.length ? (
              <EmptyState icon={<HardDrive className="h-6 w-6" />} title="No volumes" />
            ) : (
              <ul className="divide-y divide-[var(--color-border-subtle)]">
                {volumes.map((volume) => (
                  <li key={volume.name} className="flex items-center justify-between gap-3 px-5 py-3">
                    <div className="min-w-0">
                      <p className="truncate font-mono text-xs">{volume.name}</p>
                      <p className="mt-0.5 text-[0.625rem] text-faint">
                        {volume.driver}
                        {volume.size_bytes != null && ` · ${formatBytes(volume.size_bytes)}`}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {volume.managed && <Badge tone="accent">CyberForge</Badge>}
                      {volume.in_use && <Badge tone="success">in use</Badge>}
                      {can('volume:write') && !volume.in_use && (
                        <button
                          type="button"
                          aria-label={`Remove ${volume.name}`}
                          onClick={() => setConfirmVolume(volume.name)}
                          className="rounded p-1.5 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>
      )}
      </TabPanel>

      {dockerInfo && (
        <Card>
          <CardHeader>
            <CardTitle>Engine</CardTitle>
          </CardHeader>
          <CardBody>
            <dl className="grid gap-x-8 sm:grid-cols-2 lg:grid-cols-4">
              <KeyValue label="Version">{dockerInfo.version ?? '—'}</KeyValue>
              <KeyValue label="API">{dockerInfo.api_version ?? '—'}</KeyValue>
              <KeyValue label="OS">{dockerInfo.os ?? '—'}</KeyValue>
              <KeyValue label="Architecture">{dockerInfo.architecture ?? '—'}</KeyValue>
              <KeyValue label="CPUs">
                <span className="inline-flex items-center gap-1">
                  <Cpu className="h-3 w-3" aria-hidden />
                  {dockerInfo.cpus ?? '—'}
                </span>
              </KeyValue>
              <KeyValue label="Memory">{formatBytes(dockerInfo.total_memory_bytes)}</KeyValue>
              <KeyValue label="Images">{dockerInfo.images_total}</KeyValue>
              <KeyValue label="Networks">{dockerInfo.networks_total}</KeyValue>
            </dl>
          </CardBody>
        </Card>
      )}

      <ConfirmDialog
        open={confirmImage !== null}
        onClose={() => setConfirmImage(null)}
        onConfirm={() => {
          if (confirmImage) deleteImage.mutate({ imageId: confirmImage.id, force: false });
          setConfirmImage(null);
        }}
        title={`Remove '${confirmImage?.label ?? ''}'?`}
        description="Any lab that references this image pulls it again on next start."
        confirmLabel="Remove image"
        destructive
        loading={deleteImage.isPending}
      />

      <ConfirmDialog
        open={confirmVolume !== null}
        onClose={() => setConfirmVolume(null)}
        onConfirm={() => {
          if (confirmVolume) deleteVolume.mutate({ name: confirmVolume, force: false });
          setConfirmVolume(null);
        }}
        title={`Remove volume '${confirmVolume ?? ''}'?`}
        description="Its contents are deleted permanently. There is no undo."
        confirmLabel="Remove volume"
        destructive
        loading={deleteVolume.isPending}
      />

      <ConfirmDialog
        open={confirmPrune !== null}
        onClose={() => setConfirmPrune(null)}
        onConfirm={() => {
          if (confirmPrune) prune.mutate(confirmPrune);
          setConfirmPrune(null);
        }}
        title={`Prune unused ${confirmPrune ?? ''}?`}
        description={
          confirmPrune === 'volumes'
            ? 'Every volume not attached to a container is deleted, including data left behind by stopped labs. This cannot be undone.'
            : 'Everything not currently in use is removed. Anything a lab needs is pulled or recreated on next start.'
        }
        confirmLabel="Prune"
        destructive
        loading={prune.isPending}
      />

      <ConfirmDialog
        open={confirmRemove !== null}
        onClose={() => setConfirmRemove(null)}
        onConfirm={() => {
          if (confirmRemove) removeContainer.mutate({ containerId: confirmRemove, force: true });
          setConfirmRemove(null);
        }}
        title="Remove this container?"
        description="The container is deleted. Volumes are retained. If it belongs to a lab, the lab's service record is detached."
        confirmLabel="Remove"
        destructive
        loading={removeContainer.isPending}
      />

      <ImageBuildDrawer open={buildOpen} onClose={() => setBuildOpen(false)} />
    </div>
  );
}
