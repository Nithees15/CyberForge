// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Write a Dockerfile in the browser and build it.
 *
 * The gap this closes: every image had to come from a registry, so authoring a
 * challenge meant dropping to a terminal. That put the platform's central task
 * out of reach of anyone who did not already know Docker.
 *
 * The panel is deliberately blunt about what a build *is*. `RUN` executes as
 * root on the Docker host — more privilege than any lab container has — and
 * someone about to press the button should know that without reading an ADR.
 */

import { useState } from 'react';
import { Hammer, Plus, Trash2 } from 'lucide-react';

import {
  Badge,
  Button,
  Input,
  Textarea,
} from '@/components/ui';
import { Drawer, LogViewer } from '@/components/ui/controls';
import { useSystemInfo } from '@/hooks/use-platform';
import {
  useBuildLog,
  useCreateImageBuild,
  type ImageBuildInput,
} from '@/hooks/use-image-builds';

const STARTER = `FROM alpine:3.20

# Everything a lab container runs under cap_drop: ALL, so avoid anything
# needing capabilities — no ping, no raw sockets, no binding below port 1024.
RUN adduser -D -u 10001 app
USER app

COPY app/ /app/
WORKDIR /app

CMD ["sh", "-c", "echo ready && sleep infinity"]
`;

export interface ImageBuildDrawerProps {
  open: boolean;
  onClose: () => void;
}

export function ImageBuildDrawer({ open, onClose }: ImageBuildDrawerProps) {
  const { data: system } = useSystemInfo();
  const create = useCreateImageBuild();

  const [reference, setReference] = useState('');
  const [dockerfile, setDockerfile] = useState(STARTER);
  const [files, setFiles] = useState<{ path: string; content: string }[]>([]);
  const [buildId, setBuildId] = useState<string | null>(null);
  const [follow, setFollow] = useState(true);

  const { lines, status, complete } = useBuildLog(buildId ?? undefined);
  const enabled = system?.features?.image_build !== false;

  const submit = () => {
    const input: ImageBuildInput = {
      reference: reference.trim(),
      dockerfile,
      ...(files.length ? { files: files.filter((f) => f.path.trim()) } : {}),
    };
    create.mutate(input, { onSuccess: (build) => setBuildId(build.id) });
  };

  const reset = () => {
    setBuildId(null);
    setReference('');
    setDockerfile(STARTER);
    setFiles([]);
  };

  return (
    <Drawer open={open} onClose={onClose} title="Build an image" width="xl">
      <div className="space-y-4">
        <div className="rounded-lg border border-warning/40 bg-warning-soft px-3 py-2.5">
          <p className="text-xs font-medium text-warning">What a build does</p>
          <p className="mt-1 text-xs text-muted">
            Every <code className="font-mono">RUN</code> instruction executes{' '}
            <strong>as root on the Docker host</strong> — more privilege than any lab container
            has. Builds are audited, and are available to instructors and administrators only.
          </p>
        </div>

        {!enabled && (
          <div role="alert" className="rounded-lg border border-subtle bg-surface-raised px-3 py-2.5">
            <p className="text-xs text-muted">
              Building is disabled on this server. An operator can enable it with{' '}
              <code className="font-mono">CYBERFORGE_IMAGE_BUILD_ENABLED=1</code>.
            </p>
          </div>
        )}

        {buildId ? (
          <BuildProgress
            reference={reference}
            status={status}
            complete={complete}
            lines={lines}
            follow={follow}
            onFollowChange={setFollow}
            onReset={reset}
          />
        ) : (
          <>
            <Input
              label="Tag"
              value={reference}
              onChange={(event) => setReference(event.target.value)}
              placeholder="hello-flag:1"
              hint="A bare name:tag. Builds are local — there is no registry to push to."
              required
            />

            <div>
              <label
                htmlFor="dockerfile"
                className="mb-1.5 block text-xs font-medium text-muted"
              >
                Dockerfile
              </label>
              <Textarea
                id="dockerfile"
                value={dockerfile}
                onChange={(event) => setDockerfile(event.target.value)}
                rows={16}
                className="font-mono text-xs"
                spellCheck={false}
              />
            </div>

            <FileList files={files} onChange={setFiles} />

            <div className="flex items-center justify-end gap-2 border-t border-subtle pt-3">
              <Button variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button
                variant="primary"
                loading={create.isPending}
                disabled={!enabled || !reference.trim() || !dockerfile.trim()}
                onClick={submit}
                leftIcon={<Hammer className="h-3.5 w-3.5" />}
              >
                Build
              </Button>
            </div>
          </>
        )}
      </div>
    </Drawer>
  );
}

function BuildProgress({
  reference,
  status,
  complete,
  lines,
  follow,
  onFollowChange,
  onReset,
}: {
  reference: string;
  status: string | null;
  complete: boolean;
  lines: string[];
  follow: boolean;
  onFollowChange: (follow: boolean) => void;
  onReset: () => void;
}) {
  const tone =
    status === 'succeeded' ? 'success' : status === 'failed' ? 'danger' : 'warning';

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <code className="font-mono text-sm">{reference}</code>
        <Badge tone={tone}>{status ?? 'queued'}</Badge>
        {!complete && <span className="text-xs text-faint">following…</span>}
      </div>

      {status === 'failed' && (
        <p className="text-xs text-muted">
          The log below is the whole story — a build failure is almost always the last
          non-blank line before the error.
        </p>
      )}

      <LogViewer
        lines={lines}
        follow={follow}
        onFollowChange={onFollowChange}
        emptyMessage="Waiting for the daemon to start the build…"
        className="h-96"
      />

      <div className="flex justify-end gap-2 border-t border-subtle pt-3">
        <Button variant="secondary" onClick={onReset} disabled={!complete}>
          Build another
        </Button>
      </div>
    </div>
  );
}

function FileList({
  files,
  onChange,
}: {
  files: { path: string; content: string }[];
  onChange: (files: { path: string; content: string }[]) => void;
}) {
  const update = (index: number, patch: Partial<{ path: string; content: string }>) =>
    onChange(files.map((file, i) => (i === index ? { ...file, ...patch } : file)));

  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between">
        <span className="text-xs font-medium text-muted">Files</span>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => onChange([...files, { path: '', content: '' }])}
          leftIcon={<Plus className="h-3 w-3" />}
        >
          Add file
        </Button>
      </div>
      <p className="mb-2 text-xs text-faint">
        Placed beside the Dockerfile, so <code className="font-mono">COPY app/ /app/</code> works.
        There is no directory upload — a path on your machine is not on the server.
      </p>

      {files.map((file, index) => (
        <div key={index} className="mb-2 rounded-lg border border-subtle p-2">
          <div className="mb-1.5 flex items-center gap-2">
            <Input
              value={file.path}
              onChange={(event) => update(index, { path: event.target.value })}
              placeholder="app/server.py"
              aria-label={`File ${index + 1} path`}
              className="font-mono text-xs"
            />
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label={`Remove file ${index + 1}`}
              onClick={() => onChange(files.filter((_, i) => i !== index))}
            >
              <Trash2 className="h-3.5 w-3.5 text-danger" aria-hidden />
            </Button>
          </div>
          <Textarea
            value={file.content}
            onChange={(event) => update(index, { content: event.target.value })}
            rows={5}
            className="font-mono text-xs"
            aria-label={`File ${index + 1} content`}
            spellCheck={false}
          />
        </div>
      ))}
    </div>
  );
}
