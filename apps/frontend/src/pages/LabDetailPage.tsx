// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import {
  Archive,
  ArchiveRestore,
  Camera,
  Copy,
  Download,
  Moon,
  Play,
  RefreshCw,
  Plus,
  RotateCcw,
  Save,
  Server,
  Square,
  Trash2,
} from 'lucide-react';
import type { LabAction, LabNetworkSpec, LabService, LabServiceInput } from '@cyberforge/shared-types';

import { LabStatusBadge, statusHelp } from '@/components/LabStatusBadge';
import { LabBrief } from '@/components/labs/LabBrief';
import { ServiceEditor, ServiceSummary } from '@/components/labs/ServiceEditor';
import { NetworkingPanel } from '@/components/labs/NetworkingPanel';
import { TopologyView } from '@/components/networks/TopologyView';
import { PayloadWorkbench } from '@/components/labs/PayloadWorkbench';
import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  Checkbox,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Input,
  KeyValue,
  Modal,
  Skeleton,
  Textarea,
  Tooltip,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import {
  useCloneLab,
  useCreateSnapshot,
  useDeleteLab,
  useDeleteSnapshot,
  useExportLab,
  useLab,
  useLabAction,
  useReconcileLab,
  useRestoreSnapshot,
  useSnapshots,
  useUpdateLab,
} from '@/hooks/use-labs';
import {
  useAddLabService,
  useDeleteLabService,
  useSaveAsTemplate,
  useUpdateLabService,
} from '@/hooks/use-control';
import { useSystemInfo } from '@/hooks/use-platform';
import { formatBytes, formatDateTime, formatDuration, formatRelativeTime, humanize } from '@/lib/utils';

const ACTION_META: Record<
  string,
  { label: string; icon: typeof Play; variant: 'primary' | 'secondary' | 'danger'; help: string }
> = {
  start: {
    label: 'Start',
    icon: Play,
    variant: 'primary',
    help: 'Provision networks and containers, then start every service.',
  },
  stop: {
    label: 'Stop',
    icon: Square,
    variant: 'secondary',
    help: 'Stop and remove containers. Memory is freed; volumes are kept.',
  },
  sleep: {
    label: 'Sleep',
    icon: Moon,
    variant: 'secondary',
    help: 'Pause containers. CPU is freed, memory is retained, in-container state survives.',
  },
  resume: {
    label: 'Resume',
    icon: Play,
    variant: 'primary',
    help: 'Unpause containers and continue exactly where the lab left off.',
  },
  restart: { label: 'Restart', icon: RotateCcw, variant: 'secondary', help: 'Stop, then start again.' },
  archive: {
    label: 'Archive',
    icon: Archive,
    variant: 'secondary',
    help: 'Release runtime resources and make the lab read-only. Snapshots are kept.',
  },
  unarchive: { label: 'Unarchive', icon: ArchiveRestore, variant: 'secondary', help: 'Make the lab editable again.' },
};

function SnapshotModal({
  open,
  onClose,
  labId,
  labStatus,
}: {
  open: boolean;
  onClose: () => void;
  labId: string;
  labStatus: string;
}) {
  const createSnapshot = useCreateSnapshot(labId);
  const { data: system } = useSystemInfo();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [includeVolumes, setIncludeVolumes] = useState(false);

  // Two gates, both real. The server setting is the operator's decision; the
  // running requirement is physics — Docker reads a volume only through a
  // container, so a stopped lab has nothing to read from.
  const volumesAvailable = Boolean(system?.features?.snapshot_volume_capture);
  const labIsRunning = labStatus === 'running';
  const canIncludeVolumes = volumesAvailable && labIsRunning;
  const willIncludeVolumes = canIncludeVolumes && includeVolumes;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Create a snapshot"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={createSnapshot.isPending}
            disabled={!name.trim()}
            onClick={() =>
              createSnapshot.mutate(
                {
                  name: name.trim(),
                  description: description.trim() || undefined,
                  include_volume_data: willIncludeVolumes,
                },
                {
                  onSuccess: () => {
                    setName('');
                    setDescription('');
                    setIncludeVolumes(false);
                    onClose();
                  },
                },
              )
            }
          >
            Create snapshot
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {/* Stated plainly up front: a user who believes their data is captured
            and later discovers otherwise has been badly served. */}
        <div className="rounded-lg border border-warning/40 bg-warning-soft px-3 py-2.5">
          <p className="text-xs font-medium text-warning">What a snapshot captures</p>
          <p className="mt-1 text-xs text-muted">
            The lab <strong>definition</strong> — service specs, image references, network layout and
            the lab&rsquo;s status.{' '}
            {willIncludeVolumes ? (
              <>
                With the option below it also captures the contents of each <strong>named
                volume</strong>. It still does <strong>not</strong> capture container filesystems —
                anything written outside a declared volume is not included.
              </>
            ) : (
              <>
                It does <strong>not</strong> capture container filesystems or volume contents.
                Restoring recreates containers from the recorded images; data written inside a
                container is not part of the snapshot.
              </>
            )}
          </p>
        </div>

        <Input
          label="Name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="before-exploit-attempt"
          required
          autoFocus
        />
        <Textarea
          label="Description"
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={2}
          placeholder="What state does this capture?"
        />

        {volumesAvailable && (
          <div>
            <Checkbox
              label="Also capture volume contents"
              checked={includeVolumes && labIsRunning}
              disabled={!labIsRunning}
              onChange={(event) => setIncludeVolumes(event.target.checked)}
            />
            <p className="mt-1.5 text-xs text-faint">
              {labIsRunning
                ? 'Copies each named volume into object storage. Volumes can hold material gathered during the exercise, so this is off unless you ask for it.'
                : 'Only available while the lab is running — a volume is readable only through its container.'}
            </p>
          </div>
        )}
      </div>
    </Modal>
  );
}

export default function LabDetailPage() {
  const { labId = '' } = useParams();
  const { can } = usePermission();

  const { data: lab, isLoading, isError, refetch } = useLab(labId);
  const { data: snapshots } = useSnapshots(labId);

  const runAction = useLabAction(labId);
  const reconcile = useReconcileLab(labId);
  const cloneLab = useCloneLab();
  const deleteLab = useDeleteLab();
  const exportLab = useExportLab();
  const restoreSnapshot = useRestoreSnapshot(labId);
  const deleteSnapshot = useDeleteSnapshot(labId);
  const updateLab = useUpdateLab(labId);

  const addService = useAddLabService(labId);
  const updateService = useUpdateLabService(labId);
  const deleteService = useDeleteLabService(labId);
  const saveTemplate = useSaveAsTemplate();

  const [snapshotOpen, setSnapshotOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmRestore, setConfirmRestore] = useState<string | null>(null);
  const restoringSnapshot = snapshots?.find((snapshot) => snapshot.id === confirmRestore);
  const [confirmDeleteSnapshot, setConfirmDeleteSnapshot] = useState<string | null>(null);
  const [editingService, setEditingService] = useState<LabService | null>(null);
  const [serviceEditorOpen, setServiceEditorOpen] = useState(false);
  const [confirmRemoveService, setConfirmRemoveService] = useState<LabService | null>(null);
  const [templateOpen, setTemplateOpen] = useState(false);
  const [templateName, setTemplateName] = useState('');

  // Close every per-lab panel when the lab changes. React Router reuses this
  // element for `/labs/:id`, so navigating A → B with the service editor open
  // left it holding A's service — and saving then PATCHed
  // `/labs/B/services/<A-service-id>`.
  useEffect(() => {
    setServiceEditorOpen(false);
    setEditingService(null);
    setConfirmRemoveService(null);
    setConfirmRestore(null);
    setConfirmDeleteSnapshot(null);
    setConfirmDelete(false);
    setSnapshotOpen(false);
    setTemplateOpen(false);
  }, [labId]);

  if (isLoading) {
    return (
      <div className="space-y-4" aria-hidden>
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-32" />
        <Skeleton className="h-64" />
      </div>
    );
  }

  if (isError || !lab) {
    return (
      <ErrorState
        title="Lab not found"
        description="It may have been deleted, or you may not have permission to view it."
        onRetry={() => void refetch()}
      />
    );
  }

  const canControl = can('lab:control');
  const canModify = can('lab:update');

  return (
    <div className="space-y-5">
      <PageHeader
        breadcrumbs={[{ label: 'Labs', to: '/labs' }, { label: lab.name }]}
        title={lab.name}
        description={
          <div className="flex flex-wrap items-center gap-2">
            <LabStatusBadge status={lab.status} />
            <Badge tone="neutral">{humanize(lab.category)}</Badge>
            <Badge tone="neutral">{humanize(lab.difficulty)}</Badge>
            <Badge tone={lab.visibility === 'private' ? 'neutral' : 'info'}>
              {humanize(lab.visibility)}
            </Badge>
            <span className="font-mono text-xs text-faint">{lab.slug}</span>
          </div>
        }
        actions={
          <>
            <Tooltip label="Refresh state from the Docker engine">
              <Button
                variant="ghost"
                size="sm"
                leftIcon={<RefreshCw className="h-4 w-4" />}
                loading={reconcile.isPending}
                onClick={() => reconcile.mutate()}
              >
                Reconcile
              </Button>
            </Tooltip>

            {can('lab:export') && (
              <Button
                variant="ghost"
                size="sm"
                leftIcon={<Download className="h-4 w-4" />}
                onClick={() => exportLab.mutate({ labId: lab.id, slug: lab.slug })}
              >
                Export
              </Button>
            )}

            {can('template:write') && (
              <Button
                variant="ghost"
                size="sm"
                leftIcon={<Save className="h-4 w-4" />}
                onClick={() => {
                  setTemplateName(`${lab.name} template`);
                  setTemplateOpen(true);
                }}
              >
                Save as template
              </Button>
            )}

            {can('lab:create') && (
              <Button
                variant="ghost"
                size="sm"
                leftIcon={<Copy className="h-4 w-4" />}
                loading={cloneLab.isPending}
                onClick={() => cloneLab.mutate({ labId: lab.id })}
              >
                Clone
              </Button>
            )}

            {can('lab:snapshot') && (
              <Button
                variant="secondary"
                size="sm"
                leftIcon={<Camera className="h-4 w-4" />}
                onClick={() => setSnapshotOpen(true)}
              >
                Snapshot
              </Button>
            )}

            {can('lab:delete') && (
              <Button
                variant="ghost"
                size="icon"
                aria-label="Delete lab"
                onClick={() => setConfirmDelete(true)}
              >
                <Trash2 className="h-4 w-4 text-danger" aria-hidden />
              </Button>
            )}
          </>
        }
      />

      {/* Lifecycle actions. Only legal transitions are rendered — the server
          publishes them, so the UI never offers an action that would 409. */}
      {canControl && (
        <Card>
          <CardBody className="flex flex-wrap items-center gap-2">
            <span className="mr-1 text-xs text-faint">{statusHelp(lab.status)}</span>
            <div className="ml-auto flex flex-wrap gap-2">
              {lab.allowed_actions
                .filter((action): action is LabAction => action in ACTION_META)
                .map((action) => {
                  const meta = ACTION_META[action]!;
                  const Icon = meta.icon;
                  return (
                    <Tooltip key={action} label={meta.help}>
                      <Button
                        size="sm"
                        variant={meta.variant}
                        leftIcon={<Icon className="h-4 w-4" />}
                        loading={runAction.isPending && runAction.variables?.action === action}
                        disabled={runAction.isPending}
                        onClick={() => runAction.mutate({ action })}
                      >
                        {meta.label}
                      </Button>
                    </Tooltip>
                  );
                })}
              {lab.allowed_actions.length === 0 && (
                <span className="text-xs text-faint">No lifecycle actions available in this state.</span>
              )}
            </div>
          </CardBody>
        </Card>
      )}

      {lab.status === 'error' && lab.status_message && (
        <div role="alert" className="rounded-xl border border-danger/40 bg-danger-soft px-4 py-3">
          <p className="text-sm font-medium text-danger">The last operation failed</p>
          <p className="mt-1 text-xs text-muted">{lab.status_message}</p>
        </div>
      )}

      {/* The brief comes first when there is one: it is what the lab is *for*,
          and burying it under the service list makes a guided lab look like an
          ordinary one. Renders nothing when the lab declares neither a brief
          nor a check. */}
      <LabBrief lab={lab} />

      <div className="grid gap-4 lg:grid-cols-3">
        {/* Services */}
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Services ({lab.services.length})</CardTitle>
            {canModify && (
              <Button
                size="sm"
                variant="primary"
                leftIcon={<Plus className="h-4 w-4" />}
                onClick={() => {
                  setEditingService(null);
                  setServiceEditorOpen(true);
                }}
              >
                Add service
              </Button>
            )}
          </CardHeader>
          <CardBody className="p-0">
            {lab.services.length === 0 ? (
              <EmptyState
                icon={<Server className="h-6 w-6" />}
                title="No services defined"
                description={
                  canModify
                    ? 'A lab is one or more containers. Add the first one to make this lab startable.'
                    : 'This lab has no services yet.'
                }
                action={
                  canModify ? (
                    <Button
                      variant="primary"
                      leftIcon={<Plus className="h-4 w-4" />}
                      onClick={() => {
                        setEditingService(null);
                        setServiceEditorOpen(true);
                      }}
                    >
                      Add a service
                    </Button>
                  ) : undefined
                }
              />
            ) : (
              <ul className="divide-y divide-[var(--color-border-subtle)]">
                {lab.services.map((service) => (
                  <li key={service.id} className="px-5 py-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <p className="truncate text-sm font-medium">{service.name}</p>
                          {service.is_entrypoint && <Badge tone="accent">entrypoint</Badge>}
                        </div>
                        <p className="mt-0.5 truncate font-mono text-[0.6875rem] text-faint">
                          {service.image}
                        </p>
                        {service.description && (
                          <p className="mt-1 text-xs text-muted">{service.description}</p>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <Badge
                          tone={
                            service.state === 'running'
                              ? 'success'
                              : service.state === 'paused'
                                ? 'info'
                                : service.state === 'dead'
                                  ? 'danger'
                                  : 'neutral'
                          }
                          dot
                        >
                          {service.state}
                        </Badge>
                        {canModify && (
                          <>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                setEditingService(service);
                                setServiceEditorOpen(true);
                              }}
                            >
                              Edit
                            </Button>
                            <button
                              type="button"
                              aria-label={`Remove ${service.name}`}
                              onClick={() => setConfirmRemoveService(service)}
                              className="rounded p-1.5 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    <div className="mt-2">
                      <ServiceSummary service={service} />
                    </div>

                    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[0.6875rem] text-faint">
                      {service.ports.length > 0 && (
                        <span>
                          Ports:{' '}
                          {service.ports
                            .map((p) => `${p.host ? `${p.host}→` : ''}${p.container}/${p.protocol ?? 'tcp'}`)
                            .join(', ')}
                        </span>
                      )}
                      {service.networks.length > 0 && <span>Networks: {service.networks.join(', ')}</span>}
                      {service.memory_limit_mb && <span>Memory: {service.memory_limit_mb} MB</span>}
                      {service.cpu_limit && <span>CPU: {service.cpu_limit}</span>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>

        {/* Networking — isolation is coupled to published ports (ADR-0033). */}
        <div className="lg:col-span-2">
          <NetworkingPanel
            services={lab.services}
            spec={(lab.networks_spec ?? []) as LabNetworkSpec[]}
            editable={canModify}
            saving={updateLab.isPending}
            onChange={(next) => updateLab.mutate({ networks_spec: next })}
          />
        </div>

        {/* Topology — the same view the Networks page shows, scoped to this
            lab. Isolation is the single most misread thing about a lab, and a
            picture of which networks are routed and what is attached to them
            answers it faster than the settings that produced it. */}
        <div className="lg:col-span-2">
          <Card>
            <CardHeader>
              <CardTitle>Topology</CardTitle>
            </CardHeader>
            <CardBody>
              <TopologyView labId={lab.id} />
            </CardBody>
          </Card>
        </div>

        {/* Payload workbench — the answer to "how do I access the player
            service". Poke the target from inside its own network, no shell and
            no exposed port required. Only worth showing once the lab is running,
            and only to someone allowed to use it. */}
        {can('workbench:use') && lab.services.length > 0 && (
          <div className="lg:col-span-3">
            <Card>
              <CardHeader>
                <CardTitle>Payload workbench</CardTitle>
              </CardHeader>
              <CardBody>
                <PayloadWorkbench lab={lab} />
              </CardBody>
            </Card>
          </div>
        )}

        {/* Metadata */}
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Details</CardTitle>
            </CardHeader>
            <CardBody>
              <dl className="space-y-0.5">
                <KeyValue label="Owner">{lab.owner_username ?? '—'}</KeyValue>
                <KeyValue label="Revision">{lab.revision}</KeyValue>
                <KeyValue label="Memory limit">
                  {lab.memory_limit_mb ? `${lab.memory_limit_mb} MB` : 'unset'}
                </KeyValue>
                <KeyValue label="CPU limit">{lab.cpu_limit ?? 'unset'}</KeyValue>
                <KeyValue label="Auto-sleep">
                  {lab.auto_sleep_minutes ? `${lab.auto_sleep_minutes} min idle` : 'disabled'}
                </KeyValue>
                <KeyValue label="Total runtime">{formatDuration(lab.total_runtime_seconds)}</KeyValue>
                <KeyValue label="Created">{formatDateTime(lab.created_at)}</KeyValue>
                <KeyValue label="Last activity">{formatRelativeTime(lab.last_activity_at)}</KeyValue>
              </dl>
            </CardBody>
          </Card>

          {lab.objective && (
            <Card>
              <CardHeader>
                <CardTitle>Objective</CardTitle>
              </CardHeader>
              <CardBody>
                <p className="whitespace-pre-line text-xs leading-relaxed text-muted">{lab.objective}</p>
              </CardBody>
            </Card>
          )}
        </div>
      </div>

      {/* Snapshots */}
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Snapshots ({snapshots?.length ?? 0})</CardTitle>
            <p className="mt-0.5 text-xs text-muted">
              Definition captures. Volume contents are included only where a snapshot says so.
            </p>
          </div>
        </CardHeader>
        <CardBody className="p-0">
          {!snapshots?.length ? (
            <EmptyState
              icon={<Camera className="h-6 w-6" />}
              title="No snapshots"
              description="Capture the lab definition so you can return to a known-good configuration."
            />
          ) : (
            <ul className="divide-y divide-[var(--color-border-subtle)]">
              {snapshots.map((snapshot) => (
                <li key={snapshot.id} className="flex flex-wrap items-center gap-3 px-5 py-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-sm font-medium">{snapshot.name}</p>
                      <Badge
                        tone={
                          snapshot.status === 'ready'
                            ? 'success'
                            : snapshot.status === 'failed'
                              ? 'danger'
                              : 'warning'
                        }
                      >
                        {snapshot.status}
                      </Badge>
                      {snapshot.kind !== 'manual' && <Badge tone="neutral">{humanize(snapshot.kind)}</Badge>}
                      {/* Visible in the list, because "restore this one" is
                          irreversible and whether it carries data changes what
                          restoring it means. */}
                      {snapshot.captures_volume_data && (
                        <Badge tone="info">
                          + {snapshot.volume_archive_count} volume
                          {snapshot.volume_archive_count === 1 ? '' : 's'}
                        </Badge>
                      )}
                    </div>
                    {snapshot.description && (
                      <p className="mt-0.5 truncate text-xs text-muted">{snapshot.description}</p>
                    )}
                    <p className="mt-0.5 text-[0.625rem] text-faint">
                      {formatBytes(snapshot.size_bytes)} · {formatRelativeTime(snapshot.created_at)}
                      {snapshot.restore_count > 0 && ` · restored ${snapshot.restore_count}×`}
                    </p>
                  </div>

                  {can('lab:snapshot') && (
                    <div className="flex shrink-0 gap-1.5">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={snapshot.status !== 'ready'}
                        onClick={() => setConfirmRestore(snapshot.id)}
                      >
                        Restore
                      </Button>
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        aria-label={`Delete snapshot ${snapshot.name}`}
                        // Confirmed, like the Restore action beside it. A
                        // snapshot is the only record of a lab definition at a
                        // point in time, and deleting one was a single
                        // unguarded click.
                        onClick={() => setConfirmDeleteSnapshot(snapshot.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </CardBody>
      </Card>

      <SnapshotModal
        open={snapshotOpen}
        onClose={() => setSnapshotOpen(false)}
        labId={labId}
        labStatus={lab.status}
      />

      <ServiceEditor
        open={serviceEditorOpen}
        onClose={() => setServiceEditorOpen(false)}
        service={editingService}
        saving={addService.isPending || updateService.isPending}
        labNetworks={((lab.networks_spec ?? []) as LabNetworkSpec[]).map((entry) => ({
          name: entry.name,
          internal: entry.internal,
        }))}
        onSubmit={(input: LabServiceInput) => {
          const done = { onSuccess: () => setServiceEditorOpen(false) };
          if (editingService) {
            updateService.mutate({ serviceId: editingService.id, input }, done);
          } else {
            addService.mutate(input, done);
          }
        }}
      />

      <Modal
        open={templateOpen}
        onClose={() => setTemplateOpen(false)}
        title="Save as a template"
        description="Captures this lab's services and networking so it can be instantiated repeatedly."
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setTemplateOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={saveTemplate.isPending}
              disabled={!templateName.trim()}
              onClick={() =>
                saveTemplate.mutate(
                  { name: templateName.trim(), lab_id: lab.id },
                  { onSuccess: () => setTemplateOpen(false) },
                )
              }
            >
              Save template
            </Button>
          </>
        }
      >
        <Input
          label="Template name"
          value={templateName}
          onChange={(event) => setTemplateName(event.target.value)}
          placeholder={`${lab.name} template`}
        />
      </Modal>

      <ConfirmDialog
        open={confirmRemoveService !== null}
        onClose={() => setConfirmRemoveService(null)}
        onConfirm={() => {
          if (confirmRemoveService) deleteService.mutate(confirmRemoveService.id);
          setConfirmRemoveService(null);
        }}
        title={`Remove '${confirmRemoveService?.name ?? ''}'?`}
        description="Its container and any anonymous volumes go with it. Named volumes are kept."
        confirmLabel="Remove service"
        destructive
      />

      <ConfirmDialog
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        onConfirm={() => {
          deleteLab.mutate({ labId: lab.id });
          setConfirmDelete(false);
        }}
        title={`Delete '${lab.name}'?`}
        description="The lab is soft-deleted and can be restored by an administrator. Its containers must already be stopped."
        confirmLabel="Delete lab"
        destructive
        loading={deleteLab.isPending}
      />

      <ConfirmDialog
        open={confirmRestore !== null}
        onClose={() => setConfirmRestore(null)}
        onConfirm={() => {
          if (confirmRestore) {
            // Restoring the data is implied by having chosen a snapshot that
            // carries it — a second prompt for something the snapshot exists to
            // do would be noise. The description says what will happen.
            restoreSnapshot.mutate({
              snapshotId: confirmRestore,
              restoreVolumeData: restoringSnapshot?.captures_volume_data ?? false,
            });
          }
          setConfirmRestore(null);
        }}
        title="Restore this snapshot?"
        description={
          restoringSnapshot?.captures_volume_data
            ? 'The lab definition will be replaced and the captured volume contents will be written back the next time the lab starts, overwriting whatever is there now. A safety snapshot of the current definition is taken first. The lab must be stopped.'
            : 'The lab definition will be replaced. A safety snapshot of the current state is taken first, so this is reversible. The lab must be stopped.'
        }
        confirmLabel="Restore"
        destructive={restoringSnapshot?.captures_volume_data}
        loading={restoreSnapshot.isPending}
      />

      <ConfirmDialog
        open={confirmDeleteSnapshot !== null}
        onClose={() => setConfirmDeleteSnapshot(null)}
        onConfirm={() => {
          if (confirmDeleteSnapshot) {
            deleteSnapshot.mutate(confirmDeleteSnapshot, {
              onSuccess: () => setConfirmDeleteSnapshot(null),
            });
          }
        }}
        title="Delete this snapshot?"
        description="The recorded lab definition is removed permanently. Any lab currently running is unaffected."
        confirmLabel="Delete snapshot"
        destructive
        loading={deleteSnapshot.isPending}
      />
    </div>
  );
}
