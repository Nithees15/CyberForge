// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Lab service editor.
 *
 * A lab is N containers across M networks. Without this, the UI could create a
 * lab but never put anything in it — which is what shipped before.
 *
 * The editor mirrors the API contract exactly (`LabServiceCreate`), and repeats
 * the two constraints the backend enforces, at the point where they are about
 * to be violated rather than after a rejected save:
 *
 *   - a published port on an isolated network is silently unroutable (ADR-0033)
 *   - bind-mounting the Docker socket or /etc escapes lab isolation
 */

import { useEffect, useState } from 'react';
import { AlertTriangle, ExternalLink, Network, Plus, Trash2 } from 'lucide-react';

import { ImagePicker } from '@/components/containers/ImagePicker';
import type { LabService, LabServiceInput, VolumeMount } from '@cyberforge/shared-types';

import {
  Badge,
  Button,
  Checkbox,
  Input,
  Select,
  Textarea,
} from '@/components/ui';
import { Collapse, Drawer, KeyValueEditor, ListEditor } from '@/components/ui/controls';

const RESTART_POLICIES = ['no', 'on-failure', 'always', 'unless-stopped'] as const;
const PROTOCOLS = ['tcp', 'udp', 'sctp'] as const;
const MOUNT_TYPES = ['volume', 'bind', 'tmpfs'] as const;

/** Host paths the backend refuses to bind-mount, repeated here as a warning. */
const FORBIDDEN_BIND_PREFIXES = [
  '/var/run/docker.sock',
  '/etc',
  '/root',
  '/proc',
  '/sys',
  '/boot',
  '/dev',
];

interface PortDraft {
  container: string;
  host: string;
  protocol: string;
  description: string;
}

interface VolumeDraft {
  source: string;
  target: string;
  type: string;
  mode: string;
}

function emptyForm(): {
  name: string;
  description: string;
  image: string;
  command: string;
  entrypoint: string;
  working_dir: string;
  user: string;
  environment: Record<string, string>;
  networks: string[];
  cpu_limit: string;
  memory_limit_mb: string;
  restart_policy: string;
  position: string;
  is_entrypoint: boolean;
  capabilities_add: string[];
  capabilities_drop: string[];
  privileged: boolean;
  healthcheck_test: string;
  healthcheck_interval: string;
  healthcheck_retries: string;
} {
  return {
    name: '',
    description: '',
    image: '',
    command: '',
    entrypoint: '',
    working_dir: '',
    user: '',
    environment: {},
    networks: ['labnet'],
    cpu_limit: '',
    memory_limit_mb: '512',
    restart_policy: 'unless-stopped',
    position: '0',
    is_entrypoint: false,
    capabilities_add: [],
    capabilities_drop: ['ALL'],
    privileged: false,
    healthcheck_test: '',
    healthcheck_interval: '30',
    healthcheck_retries: '3',
  };
}

export function ServiceEditor({
  open,
  onClose,
  onSubmit,
  service,
  saving,
  /** Networks declared on the lab, with their isolation, for the port warning. */
  labNetworks,
}: {
  open: boolean;
  onClose: () => void;
  onSubmit: (input: LabServiceInput) => void;
  service?: LabService | null;
  saving?: boolean;
  labNetworks: Array<{ name: string; internal: boolean }>;
}) {
  const [form, setForm] = useState(emptyForm());
  const [ports, setPorts] = useState<PortDraft[]>([]);
  const [volumes, setVolumes] = useState<VolumeDraft[]>([]);
  const [error, setError] = useState<string | null>(null);

  // Reset whenever the drawer opens so a previous edit never leaks into a new
  // one — a stale image name silently applied to the wrong service is the kind
  // of bug that is very hard to notice.
  useEffect(() => {
    if (!open) return;
    setError(null);
    if (service) {
      setForm({
        name: service.name,
        description: service.description ?? '',
        image: service.image,
        command: service.command ?? '',
        entrypoint: service.entrypoint ?? '',
        working_dir: service.working_dir ?? '',
        user: service.user ?? '',
        environment: Object.fromEntries(
          Object.entries(service.environment ?? {}).map(([k, v]) => [k, String(v)]),
        ),
        networks: service.networks?.length ? [...service.networks] : ['labnet'],
        cpu_limit: service.cpu_limit != null ? String(service.cpu_limit) : '',
        memory_limit_mb: service.memory_limit_mb != null ? String(service.memory_limit_mb) : '',
        restart_policy: service.restart_policy ?? 'unless-stopped',
        position: String(service.position ?? 0),
        is_entrypoint: Boolean(service.is_entrypoint),
        capabilities_add: (service.capabilities?.add as string[] | undefined) ?? [],
        capabilities_drop: (service.capabilities?.drop as string[] | undefined) ?? ['ALL'],
        privileged: Boolean(service.capabilities?.privileged),
        healthcheck_test: ((service.healthcheck?.test as string[] | undefined) ?? []).join(' '),
        healthcheck_interval: String(service.healthcheck?.interval_seconds ?? 30),
        healthcheck_retries: String(service.healthcheck?.retries ?? 3),
      });
      setPorts(
        (service.ports ?? []).map((port) => ({
          container: String(port.container ?? ''),
          host: port.host != null ? String(port.host) : '',
          protocol: String(port.protocol ?? 'tcp'),
          description: String(port.description ?? ''),
        })),
      );
      setVolumes(
        (service.volumes ?? []).map((volume) => ({
          source: String(volume.source ?? ''),
          target: String(volume.target ?? ''),
          type: String(volume.type ?? 'volume'),
          mode: String(volume.mode ?? 'rw'),
        })),
      );
    } else {
      setForm(emptyForm());
      setPorts([]);
      setVolumes([]);
    }
  }, [open, service]);

  const update = <K extends keyof ReturnType<typeof emptyForm>>(
    key: K,
    value: ReturnType<typeof emptyForm>[K],
  ) => setForm((current) => ({ ...current, [key]: value }));

  // -- the port trap (ADR-0033) --------------------------------------------
  const publishesHostPort = ports.some((port) => port.host.trim() !== '');
  const isolatedAttached = form.networks.filter(
    (name) => labNetworks.find((network) => network.name === name)?.internal !== false,
  );
  const portTrap = publishesHostPort && isolatedAttached.length > 0;

  const forbiddenBind = volumes.find(
    (volume) =>
      volume.type === 'bind' &&
      FORBIDDEN_BIND_PREFIXES.some(
        (prefix) =>
          volume.source.replace(/\\/g, '/').replace(/\/+$/, '') === prefix ||
          volume.source.replace(/\\/g, '/').startsWith(`${prefix}/`),
      ),
  );

  const privilegedHostPort = ports.find(
    (port) => port.host.trim() !== '' && Number(port.host) > 0 && Number(port.host) < 1024,
  );

  const submit = () => {
    setError(null);

    // These mirror `apps/backend/app/schemas/lab.py`. Checking here is not
    // belt-and-braces duplication: without it the server's 422 arrives as a
    // generic toast with no pointer to the offending field, and "My Web Server"
    // or a 5000-second health interval fails for reasons the form never
    // explained. The server remains the authority; this makes it teachable.
    const name = form.name.trim().toLowerCase();
    if (!name) return setError('A service name is required.');
    if (!/^[a-z0-9][a-z0-9_-]{0,62}$/.test(name)) {
      return setError(
        'A service name must be lowercase letters, digits, "-" or "_", and start with a letter or digit. It becomes the container’s DNS name.',
      );
    }
    if (!form.image.trim()) return setError('An image reference is required.');
    if (!/^[a-zA-Z0-9][\w./-]*(:[\w.-]+)?(@sha256:[a-f0-9]{64})?$/.test(form.image.trim())) {
      return setError(`'${form.image.trim()}' is not a valid image reference.`);
    }

    const memory = form.memory_limit_mb.trim();
    if (memory && (!/^\d+$/.test(memory) || Number(memory) < 16 || Number(memory) > 131_072)) {
      return setError('Memory must be a whole number between 16 and 131072 MB.');
    }
    const cpu = form.cpu_limit.trim();
    if (cpu && (Number.isNaN(Number(cpu)) || Number(cpu) <= 0 || Number(cpu) > 64)) {
      return setError('CPU limit must be greater than 0 and at most 64.');
    }
    const position = form.position.trim();
    if (position && (!/^\d+$/.test(position) || Number(position) > 999)) {
      return setError('Start order must be a whole number between 0 and 999.');
    }

    const interval = form.healthcheck_interval.trim();
    if (form.healthcheck_test.trim() && interval) {
      if (!/^\d+$/.test(interval) || Number(interval) < 1 || Number(interval) > 3600) {
        return setError('Health-check interval must be between 1 and 3600 seconds.');
      }
      const retries = form.healthcheck_retries.trim();
      if (retries && (!/^\d+$/.test(retries) || Number(retries) < 1 || Number(retries) > 20)) {
        return setError('Health-check retries must be between 1 and 20.');
      }
    }

    const badEnvName = Object.keys(form.environment).find(
      (key) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(key),
    );
    if (badEnvName) {
      return setError(
        `'${badEnvName}' is not a valid environment variable name — letters, digits and underscore only, not starting with a digit.`,
      );
    }

    for (const port of ports) {
      const container = Number(port.container);
      if (!port.container.trim() || !Number.isInteger(container) || container < 1 || container > 65535) {
        return setError('Every port needs a container port between 1 and 65535.');
      }
      if (port.host.trim() && !/^\d+$/.test(port.host.trim())) {
        return setError(`Host port '${port.host}' is not a number.`);
      }
    }
    const publishedHosts = ports.map((port) => port.host.trim()).filter(Boolean);
    const duplicateHost = publishedHosts.find(
      (host, index) => publishedHosts.indexOf(host) !== index,
    );
    if (duplicateHost) {
      return setError(`Host port ${duplicateHost} is published twice — each must be unique.`);
    }
    const targets = volumes.map((volume) => volume.target.trim()).filter(Boolean);
    const duplicateTarget = targets.find((target, index) => targets.indexOf(target) !== index);
    if (duplicateTarget) {
      return setError(`Two volumes both mount at '${duplicateTarget}'.`);
    }
    if (forbiddenBind) {
      return setError(
        `Bind-mounting '${forbiddenBind.source}' would break lab isolation and will be refused.`,
      );
    }
    if (privilegedHostPort) {
      return setError(
        `Host port ${privilegedHostPort.host} is privileged (<1024). Choose a port at or above 1024.`,
      );
    }

    const healthTest = form.healthcheck_test.trim();
    const input: LabServiceInput = {
      name: form.name.trim().toLowerCase(),
      description: form.description.trim() || null,
      image: form.image.trim(),
      command: form.command.trim() || null,
      entrypoint: form.entrypoint.trim() || null,
      working_dir: form.working_dir.trim() || null,
      user: form.user.trim() || null,
      environment: form.environment,
      networks: form.networks,
      ports: ports
        .filter((port) => port.container.trim() !== '')
        .map((port) => ({
          container: Number(port.container),
          host: port.host.trim() ? Number(port.host) : null,
          protocol: port.protocol,
          description: port.description.trim() || null,
        })),
      volumes: volumes
        .filter((volume) => volume.source.trim() && volume.target.trim())
        .map((volume) => ({
          source: volume.source.trim(),
          target: volume.target.trim(),
          type: volume.type as VolumeMount['type'],
          mode: volume.mode as VolumeMount['mode'],
        })),
      capabilities: {
        add: form.capabilities_add,
        drop: form.capabilities_drop,
        privileged: form.privileged,
      },
      healthcheck: healthTest
        ? {
            test: healthTest.startsWith('CMD') ? healthTest.split(/\s+/) : ['CMD-SHELL', healthTest],
            interval_seconds: Number(form.healthcheck_interval) || 30,
            timeout_seconds: 5,
            retries: Number(form.healthcheck_retries) || 3,
            start_period_seconds: 10,
          }
        : null,
      cpu_limit: form.cpu_limit.trim() ? Number(form.cpu_limit) : null,
      memory_limit_mb: form.memory_limit_mb.trim() ? Number(form.memory_limit_mb) : null,
      restart_policy: form.restart_policy,
      position: Number(form.position) || 0,
      is_entrypoint: form.is_entrypoint,
    };

    onSubmit(input);
  };

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width="lg"
      title={service ? `Edit ${service.name}` : 'Add a service'}
      description="One container in this lab. Everything here maps directly to how it is launched."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={saving} onClick={submit}>
            {service ? 'Save changes' : 'Add service'}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        {error && (
          <p role="alert" className="rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger">
            {error}
          </p>
        )}

        {/* ---------------------------------------------------- identity */}
        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            label="Name"
            hint="Lowercase; becomes the container's DNS name inside the lab."
            value={form.name}
            onChange={(event) => update('name', event.target.value)}
            placeholder="web"
          />
        </div>

        <ImagePicker
          value={form.image}
          onChange={(reference) => update('image', reference)}
          hint="Any reference your Docker engine can pull, including one you built locally."
        />

        <Input
          label="Description"
          value={form.description}
          onChange={(event) => update('description', event.target.value)}
          placeholder="What this service is for"
        />

        {/* ------------------------------------------------------ networks */}
        <ListEditor
          label="Networks"
          hint="Lab-local names. Services on the same network reach each other by service name."
          value={form.networks}
          onChange={(next) => update('networks', next)}
          placeholder="labnet"
        />

        {/* ---------------------------------------------------------- ports */}
        <div>
          <div className="mb-1.5 flex items-center justify-between">
            <p className="text-xs font-medium text-muted">Ports</p>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              leftIcon={<Plus className="h-3.5 w-3.5" />}
              onClick={() =>
                setPorts([...ports, { container: '', host: '', protocol: 'tcp', description: '' }])
              }
            >
              Add port
            </Button>
          </div>
          <p className="mb-2 text-xs text-faint">
            Leave the host port empty to keep a port reachable only from inside the lab.
          </p>

          {ports.map((port, index) => (
            <div key={index} className="mb-2 flex items-end gap-2">
              <Input
                label={index === 0 ? 'Container' : undefined}
                aria-label="Container port"
                className="w-24"
                inputMode="numeric"
                value={port.container}
                onChange={(event) => {
                  const next = [...ports];
                  next[index] = { ...port, container: event.target.value };
                  setPorts(next);
                }}
                placeholder="80"
              />
              <Input
                label={index === 0 ? 'Host' : undefined}
                aria-label="Host port"
                className="w-24"
                inputMode="numeric"
                value={port.host}
                onChange={(event) => {
                  const next = [...ports];
                  next[index] = { ...port, host: event.target.value };
                  setPorts(next);
                }}
                placeholder="8080"
              />
              <Select
                label={index === 0 ? 'Protocol' : undefined}
                aria-label="Protocol"
                className="w-24"
                value={port.protocol}
                onChange={(event) => {
                  const next = [...ports];
                  next[index] = { ...port, protocol: event.target.value };
                  setPorts(next);
                }}
              >
                {PROTOCOLS.map((protocol) => (
                  <option key={protocol} value={protocol}>
                    {protocol}
                  </option>
                ))}
              </Select>
              <button
                type="button"
                aria-label={`Remove port ${index + 1}`}
                onClick={() => setPorts(ports.filter((_, i) => i !== index))}
                className="mb-2 rounded p-1.5 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          ))}

          {portTrap && (
            <div
              role="alert"
              className="mt-2 flex gap-2 rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              <span>
                This service publishes a host port but is attached to{' '}
                <strong>{isolatedAttached.join(', ')}</strong>, which {isolatedAttached.length > 1 ? 'are' : 'is'}{' '}
                isolated. Docker accepts that and then never routes the port. Mark the network as
                routed on the Networking tab, or drop the host port — starting the lab will be
                refused otherwise.
              </span>
            </div>
          )}
        </div>

        {/* -------------------------------------------------------- volumes */}
        <div>
          <div className="mb-1.5 flex items-center justify-between">
            <p className="text-xs font-medium text-muted">Volumes</p>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              leftIcon={<Plus className="h-3.5 w-3.5" />}
              onClick={() =>
                setVolumes([...volumes, { source: '', target: '', type: 'volume', mode: 'rw' }])
              }
            >
              Add volume
            </Button>
          </div>

          {volumes.map((volume, index) => (
            <div key={index} className="mb-2 flex items-end gap-2">
              <Input
                aria-label="Source"
                className="flex-1 font-mono text-xs"
                value={volume.source}
                onChange={(event) => {
                  const next = [...volumes];
                  next[index] = { ...volume, source: event.target.value };
                  setVolumes(next);
                }}
                placeholder="data"
              />
              <Input
                aria-label="Target"
                className="flex-1 font-mono text-xs"
                value={volume.target}
                onChange={(event) => {
                  const next = [...volumes];
                  next[index] = { ...volume, target: event.target.value };
                  setVolumes(next);
                }}
                placeholder="/var/lib/data"
              />
              <Select
                aria-label="Mount type"
                className="w-24"
                value={volume.type}
                onChange={(event) => {
                  const next = [...volumes];
                  next[index] = { ...volume, type: event.target.value };
                  setVolumes(next);
                }}
              >
                {MOUNT_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </Select>
              <Select
                aria-label="Mode"
                className="w-20"
                value={volume.mode}
                onChange={(event) => {
                  const next = [...volumes];
                  next[index] = { ...volume, mode: event.target.value };
                  setVolumes(next);
                }}
              >
                <option value="rw">rw</option>
                <option value="ro">ro</option>
              </Select>
              <button
                type="button"
                aria-label={`Remove volume ${index + 1}`}
                onClick={() => setVolumes(volumes.filter((_, i) => i !== index))}
                className="mb-2 rounded p-1.5 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          ))}

          {forbiddenBind && (
            <p
              role="alert"
              className="mt-2 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-xs text-danger"
            >
              Bind-mounting <code className="font-mono">{forbiddenBind.source}</code> escapes every
              isolation boundary the platform provides. The API will refuse it.
            </p>
          )}
        </div>

        {/* --------------------------------------------------- environment */}
        <KeyValueEditor
          label="Environment"
          hint="Passed to the container at launch."
          value={form.environment}
          onChange={(next) => update('environment', next)}
        />

        {/* ------------------------------------------------------ resources */}
        <div className="grid gap-4 sm:grid-cols-3">
          <Input
            label="Memory (MB)"
            inputMode="numeric"
            value={form.memory_limit_mb}
            onChange={(event) => update('memory_limit_mb', event.target.value)}
          />
          <Input
            label="CPU limit"
            hint="Cores. Blank = unlimited."
            inputMode="decimal"
            value={form.cpu_limit}
            onChange={(event) => update('cpu_limit', event.target.value)}
            placeholder="0.5"
          />
          <Select
            label="Restart policy"
            value={form.restart_policy}
            onChange={(event) => update('restart_policy', event.target.value)}
          >
            {RESTART_POLICIES.map((policy) => (
              <option key={policy} value={policy}>
                {policy}
              </option>
            ))}
          </Select>
        </div>

        {/* -------------------------------------------------------- advanced */}
        <Collapse title="Command and entrypoint">
          <div className="space-y-4">
            <Textarea
              label="Command"
              hint="Overrides the image CMD."
              rows={2}
              className="font-mono text-xs"
              value={form.command}
              onChange={(event) => update('command', event.target.value)}
            />
            <Input
              label="Entrypoint"
              className="font-mono text-xs"
              value={form.entrypoint}
              onChange={(event) => update('entrypoint', event.target.value)}
            />
            <div className="grid gap-4 sm:grid-cols-2">
              <Input
                label="Working directory"
                className="font-mono text-xs"
                value={form.working_dir}
                onChange={(event) => update('working_dir', event.target.value)}
                placeholder="/app"
              />
              <Input
                label="User"
                className="font-mono text-xs"
                value={form.user}
                onChange={(event) => update('user', event.target.value)}
                placeholder="1000:1000"
              />
            </div>
          </div>
        </Collapse>

        <Collapse title="Health check">
          <div className="space-y-4">
            <Input
              label="Test command"
              hint="A bare command is wrapped in CMD-SHELL. Leave blank for no health check."
              className="font-mono text-xs"
              value={form.healthcheck_test}
              onChange={(event) => update('healthcheck_test', event.target.value)}
              placeholder="curl -f http://localhost || exit 1"
            />
            <div className="grid gap-4 sm:grid-cols-2">
              <Input
                label="Interval (s)"
                inputMode="numeric"
                value={form.healthcheck_interval}
                onChange={(event) => update('healthcheck_interval', event.target.value)}
              />
              <Input
                label="Retries"
                inputMode="numeric"
                value={form.healthcheck_retries}
                onChange={(event) => update('healthcheck_retries', event.target.value)}
              />
            </div>
          </div>
        </Collapse>

        <Collapse title="Capabilities and privilege">
          <div className="space-y-4">
            <ListEditor
              label="Capabilities to add"
              hint="e.g. NET_ADMIN, NET_RAW — needed by many network labs."
              value={form.capabilities_add}
              onChange={(next) => update('capabilities_add', next)}
              placeholder="NET_ADMIN"
            />
            <ListEditor
              label="Capabilities to drop"
              value={form.capabilities_drop}
              onChange={(next) => update('capabilities_drop', next)}
              placeholder="ALL"
            />
            <Checkbox
              label="Privileged"
              hint="Effectively root on the host. Some kernel-exploitation labs need it; almost nothing else does."
              checked={form.privileged}
              onChange={(event) => update('privileged', event.target.checked)}
            />
            {form.privileged && (
              <p
                role="alert"
                className="rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-xs text-danger"
              >
                A privileged container can escape to the host. Only enable this for a lab you
                deliberately built to need it, on a machine you can afford to rebuild.
              </p>
            )}
          </div>
        </Collapse>

        <Collapse title="Ordering">
          <div className="space-y-4">
            <Input
              label="Position"
              hint="Lower starts first."
              inputMode="numeric"
              value={form.position}
              onChange={(event) => update('position', event.target.value)}
            />
            <Checkbox
              label="Primary service"
              hint="The one the lab's main link points at."
              checked={form.is_entrypoint}
              onChange={(event) => update('is_entrypoint', event.target.checked)}
            />
          </div>
        </Collapse>
      </div>
    </Drawer>
  );
}

/** Compact summary row used in the services list. */
export function ServiceSummary({ service }: { service: LabService }) {
  const published = (service.ports ?? []).filter((port) => port.host);
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs text-faint">
      <code className="font-mono">{service.image}</code>
      {service.is_entrypoint && <Badge tone="accent">primary</Badge>}
      {(service.networks ?? []).map((network) => (
        <Badge key={network} tone="neutral">
          <Network className="h-3 w-3" aria-hidden /> {network}
        </Badge>
      ))}
      {published.map((port) => (
        <Badge key={`${port.host}-${port.container}`} tone="info">
          {String(port.host)}→{String(port.container)}
        </Badge>
      ))}
      {service.capabilities?.privileged ? <Badge tone="danger">privileged</Badge> : null}
      {service.memory_limit_mb ? <span>{service.memory_limit_mb} MB</span> : null}

      {/* Only rendered when the server says the address actually resolves —
          running, published, and on a routed network. Deciding that here would
          mean a second implementation of the ADR-0033 rule, and eventually a
          link to a port Docker silently never routed. */}
      {(service.endpoints ?? []).map((endpoint) => (
        <a
          key={endpoint.url}
          href={endpoint.url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1 rounded-md border border-accent/40 px-1.5 py-0.5 text-accent transition-colors hover:bg-accent-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          <ExternalLink className="h-3 w-3" aria-hidden />
          Open
        </a>
      ))}
    </div>
  );
}
