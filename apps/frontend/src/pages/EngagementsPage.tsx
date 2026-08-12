// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Crosshair, Plus, Users } from 'lucide-react';
import type { EngagementInput, Methodology } from '@cyberforge/shared-types';

import { EngagementStatusBadge } from '@/components/findings/severity';
import { PageHeader } from '@/components/layout/PageHeader';
import {
  Button,
  Card,
  CardBody,
  EmptyState,
  ErrorState,
  Input,
  Modal,
  Select,
  SkeletonCard,
  Textarea,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import { useCreateEngagement, useEngagements } from '@/hooks/use-engagements';
import { formatRelativeTime } from '@/lib/utils';

const KINDS = [
  'web',
  'network',
  'mobile',
  'cloud',
  'physical',
  'social',
  'red_team',
  'internal',
] as const;

const METHODOLOGIES: Array<{ value: Methodology; label: string; hint: string }> = [
  { value: 'black_box', label: 'Black box', hint: 'No prior knowledge of the target' },
  { value: 'grey_box', label: 'Grey box', hint: 'Partial knowledge — credentials or docs' },
  { value: 'white_box', label: 'White box', hint: 'Full access to source and architecture' },
];

const STATUS_FILTERS = [
  { value: '', label: 'All statuses' },
  { value: 'draft', label: 'Draft' },
  { value: 'scoping', label: 'Scoping' },
  { value: 'active', label: 'Active' },
  { value: 'reporting', label: 'Reporting' },
  { value: 'complete', label: 'Complete' },
  { value: 'cancelled', label: 'Cancelled' },
];

/** Newline-separated textarea → list, dropping blank lines. */
function toList(value: string): string[] {
  return value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

function NewEngagementModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const create = useCreateEngagement();
  const [form, setForm] = useState({
    name: '',
    client_name: '',
    kind: 'web',
    methodology: 'grey_box' as Methodology,
    scope_in: '',
    scope_out: '',
    rules_of_engagement: '',
    starts_on: '',
    ends_on: '',
  });

  const submit = () => {
    const input: EngagementInput = {
      name: form.name.trim(),
      client_name: form.client_name.trim() || null,
      kind: form.kind,
      methodology: form.methodology,
      scope_in: toList(form.scope_in),
      scope_out: toList(form.scope_out),
      rules_of_engagement: form.rules_of_engagement.trim() || null,
      starts_on: form.starts_on || null,
      ends_on: form.ends_on || null,
    };
    create.mutate(input, { onSuccess: () => onClose() });
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Open an engagement"
      description="An engagement gives testing work structure: a scope, a window, findings and a report."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={create.isPending}
            disabled={!form.name.trim()}
            onClick={submit}
          >
            Open engagement
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Input
          label="Name"
          value={form.name}
          onChange={(event) => setForm({ ...form, name: event.target.value })}
          placeholder="Acme Q3 external assessment"
        />
        <Input
          label="Client"
          hint="Optional. Appears on the generated report."
          value={form.client_name}
          onChange={(event) => setForm({ ...form, client_name: event.target.value })}
        />

        <div className="grid gap-4 sm:grid-cols-2">
          <Select
            label="Type"
            value={form.kind}
            onChange={(event) => setForm({ ...form, kind: event.target.value })}
          >
            {KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {kind.replace('_', ' ')}
              </option>
            ))}
          </Select>
          <Select
            label="Methodology"
            hint={METHODOLOGIES.find((m) => m.value === form.methodology)?.hint}
            value={form.methodology}
            onChange={(event) =>
              setForm({ ...form, methodology: event.target.value as Methodology })
            }
          >
            {METHODOLOGIES.map((entry) => (
              <option key={entry.value} value={entry.value}>
                {entry.label}
              </option>
            ))}
          </Select>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            label="Starts"
            type="date"
            value={form.starts_on}
            onChange={(event) => setForm({ ...form, starts_on: event.target.value })}
          />
          <Input
            label="Ends"
            type="date"
            value={form.ends_on}
            onChange={(event) => setForm({ ...form, ends_on: event.target.value })}
          />
        </div>

        <Textarea
          label="In scope"
          hint="One per line — hosts, URLs, CIDR ranges."
          rows={3}
          value={form.scope_in}
          onChange={(event) => setForm({ ...form, scope_in: event.target.value })}
          placeholder={'https://app.acme.example\n10.20.0.0/24'}
        />
        <Textarea
          label="Explicitly out of scope"
          hint="Recording exclusions matters as much as inclusions — it is the record that testing stayed within authorisation."
          rows={2}
          value={form.scope_out}
          onChange={(event) => setForm({ ...form, scope_out: event.target.value })}
        />
        <Textarea
          label="Rules of engagement"
          hint="Testing windows, prohibited techniques, escalation contacts."
          rows={3}
          value={form.rules_of_engagement}
          onChange={(event) => setForm({ ...form, rules_of_engagement: event.target.value })}
        />
      </div>
    </Modal>
  );
}

export default function EngagementsPage() {
  const [status, setStatus] = useState('');
  const [mine, setMine] = useState(false);
  const [creating, setCreating] = useState(false);
  const { can } = usePermission();
  const canCreate = can('engagement:create');

  const { data, isLoading, error, refetch } = useEngagements({
    status: status || undefined,
    mine: mine || undefined,
    page_size: 50,
  });

  return (
    <>
      <PageHeader
        title="Engagements"
        description="Scoped assessments: targets, findings with CVSS, evidence and a report at the end."
        actions={
          canCreate && (
            <Button variant="primary" leftIcon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
              New engagement
            </Button>
          )
        }
      />

      <div className="mb-4 flex flex-wrap items-end gap-3">
        <Select
          label="Status"
          className="w-44"
          value={status}
          onChange={(event) => setStatus(event.target.value)}
        >
          {STATUS_FILTERS.map((entry) => (
            <option key={entry.value} value={entry.value}>
              {entry.label}
            </option>
          ))}
        </Select>
        <Button
          variant={mine ? 'primary' : 'secondary'}
          leftIcon={<Users className="h-4 w-4" />}
          onClick={() => setMine((value) => !value)}
        >
          Mine only
        </Button>
      </div>

      {isLoading && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <SkeletonCard />
          <SkeletonCard />
          <SkeletonCard />
        </div>
      )}

      {error && <ErrorState description={error.message} onRetry={() => void refetch()} />}

      {data && data.items.length === 0 && (
        <EmptyState
          icon={<Crosshair className="h-6 w-6" />}
          title={status || mine ? 'No engagements match these filters' : 'No engagements yet'}
          description={
            status || mine
              ? 'Clear the filters to see everything.'
              : 'An engagement turns lab work into an assessment: define a scope, record findings against it, then generate the report.'
          }
          action={
            canCreate && !status && !mine ? (
              <Button variant="primary" onClick={() => setCreating(true)}>
                Open your first engagement
              </Button>
            ) : undefined
          }
        />
      )}

      {data && data.items.length > 0 && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {data.items.map((engagement) => (
            <Link key={engagement.id} to={`/engagements/${engagement.id}`} className="block">
              <Card className="h-full transition-colors hover:border-accent/40">
                <CardBody className="space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="min-w-0 truncate font-medium">{engagement.name}</h3>
                    <EngagementStatusBadge status={engagement.status} />
                  </div>

                  {engagement.client_name && (
                    <p className="text-sm text-muted">{engagement.client_name}</p>
                  )}

                  <dl className="grid grid-cols-2 gap-2 text-xs text-faint">
                    <div>
                      <dt className="uppercase tracking-wide">Type</dt>
                      <dd className="text-muted">{engagement.kind.replace('_', ' ')}</dd>
                    </div>
                    <div>
                      <dt className="uppercase tracking-wide">Methodology</dt>
                      <dd className="text-muted">{engagement.methodology.replace('_', ' ')}</dd>
                    </div>
                    <div>
                      <dt className="uppercase tracking-wide">Targets</dt>
                      <dd className="text-muted">{engagement.targets.length}</dd>
                    </div>
                    <div>
                      <dt className="uppercase tracking-wide">Updated</dt>
                      <dd className="text-muted">{formatRelativeTime(engagement.updated_at)}</dd>
                    </div>
                  </dl>
                </CardBody>
              </Card>
            </Link>
          ))}
        </div>
      )}

      <NewEngagementModal open={creating} onClose={() => setCreating(false)} />
    </>
  );
}
