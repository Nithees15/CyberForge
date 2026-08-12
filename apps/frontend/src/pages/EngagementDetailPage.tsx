// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { AlertTriangle, Crosshair, Paperclip, Plus, Target as TargetIcon, Trash2 } from 'lucide-react';
import type {
  EngagementStatus,
  Finding,
  FindingInput,
  FindingStatus,
  Severity,
} from '@cyberforge/shared-types';

import {
  EngagementStatusBadge,
  FindingStatusBadge,
  SEVERITY_ORDER,
  SeverityBadge,
  SeverityBar,
} from '@/components/findings/severity';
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
  Modal,
  Select,
  Skeleton,
  Stat,
  Textarea,
} from '@/components/ui';
import { usePermission } from '@/hooks/use-auth';
import {
  useAddEvidence,
  useAddTarget,
  useCreateFinding,
  useDeleteEngagement,
  useDeleteFinding,
  useEngagement,
  useEngagementStatistics,
  useFindingTemplates,
  useFinding,
  useFindings,
  useRemoveEvidence,
  useRemoveTarget,
  useRetestFinding,
  useScoreCvss,
  useSetEngagementStatus,
  useSetFindingStatus,
  useUpdateEngagement,
  useUpdateFinding,
} from '@/hooks/use-engagements';
import { formatDate } from '@/lib/utils';

const NEXT_STATUS: Record<EngagementStatus, EngagementStatus[]> = {
  draft: ['scoping', 'cancelled'],
  scoping: ['active', 'cancelled'],
  active: ['reporting', 'cancelled'],
  reporting: ['complete', 'active'],
  complete: [],
  cancelled: ['draft'],
};

const FINDING_STATUSES: FindingStatus[] = [
  'open',
  'confirmed',
  'remediated',
  'accepted_risk',
  'false_positive',
  'duplicate',
];

// ------------------------------------------------------------------- findings

/**
 * A blank finding form.
 *
 * `severity` starts empty, meaning "let the server decide". The API declares it
 * optional precisely so a CVSS vector can drive it — but this form used to
 * default to 'medium' and send it unconditionally, which made the derivation
 * branch unreachable and stored a 9.8 critical vector as medium while the hint
 * beside it claimed otherwise.
 */
export const emptyFinding = () => ({
  title: '',
  severity: '' as Severity | '',
  cvss_vector: '',
  summary: '',
  reproduction: '',
  impact: '',
  remediation: '',
  template_id: '',
});

export type FindingForm = ReturnType<typeof emptyFinding>;

/**
 * Turn the form into a request body.
 *
 * Exported so the severity rule is testable on its own — the defect it exists
 * for was invisible in the UI and only showed up as a wrong severity on a
 * stored finding, which no test was watching.
 */
export function buildFindingInput(form: FindingForm): FindingInput {
  return {
    title: form.title.trim(),
    // Omitted, not sent empty: the field has to be *absent* for the server to
    // derive it from the vector.
    ...(form.severity ? { severity: form.severity } : {}),
    cvss_vector: form.cvss_vector.trim() || null,
    summary: form.summary.trim() || null,
    reproduction: form.reproduction.trim() || null,
    impact: form.impact.trim() || null,
    remediation: form.remediation.trim() || null,
    template_id: form.template_id || null,
  };
}

function NewFindingModal({
  engagementId,
  open,
  onClose,
}: {
  engagementId: string;
  open: boolean;
  onClose: () => void;
}) {
  const create = useCreateFinding(engagementId);
  const scoreCvss = useScoreCvss();
  const { data: templates } = useFindingTemplates();
  const [form, setForm] = useState(emptyFinding);

  // Reset on open. Without this the modal reopens holding the previous
  // finding's title, vector and reproduction steps, and the stale CVSS score
  // is still displayed beneath an unrelated vector — an easy way to record a
  // near-duplicate by accident.
  useEffect(() => {
    if (!open) return;
    setForm(emptyFinding());
    scoreCvss.reset();
    // `scoreCvss` is a mutation object with a new identity each render, so it
    // is deliberately not a dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const submit = () => {
    create.mutate(buildFindingInput(form), { onSuccess: () => onClose() });
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Record a finding"
      description="Supply a CVSS vector and the base score is computed locally — no network call, so this works air-gapped."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={create.isPending}
            disabled={!form.title.trim()}
            onClick={submit}
          >
            Record finding
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {templates && templates.length > 0 && (
          <Select
            label="Start from a template"
            hint="Prefills the boilerplate. Anything you type below wins over the template."
            value={form.template_id}
            onChange={(event) => setForm({ ...form, template_id: event.target.value })}
          >
            <option value="">No template</option>
            {templates.map((template) => (
              <option key={template.id} value={template.id}>
                {template.title}
              </option>
            ))}
          </Select>
        )}

        <Input
          label="Title"
          value={form.title}
          onChange={(event) => setForm({ ...form, title: event.target.value })}
          placeholder="Unauthenticated SQL injection in /api/search"
        />

        <div className="grid gap-4 sm:grid-cols-2">
          <Select
            label="Severity"
            hint={
              form.severity
                ? 'Overrides the CVSS vector.'
                : form.cvss_vector.trim()
                  ? 'Derived from the vector.'
                  : 'No vector given, so this will be recorded as medium.'
            }
            value={form.severity}
            onChange={(event) =>
              setForm({ ...form, severity: event.target.value as Severity | '' })
            }
          >
            <option value="">Derive from CVSS</option>
            {SEVERITY_ORDER.map((severity) => (
              <option key={severity} value={severity}>
                {severity}
              </option>
            ))}
          </Select>
          <div>
            <Input
              label="CVSS v3.1 vector"
              hint="Optional. Sets the severity unless you choose one above."
              value={form.cvss_vector}
              onChange={(event) => setForm({ ...form, cvss_vector: event.target.value })}
              onBlur={() =>
                form.cvss_vector.trim() && scoreCvss.mutate(form.cvss_vector.trim())
              }
              placeholder="CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"
            />
            {scoreCvss.data && (
              <p className="mt-1 text-xs text-muted">
                Scores <strong>{scoreCvss.data.score.toFixed(1)}</strong> (
                {scoreCvss.data.severity}), computed locally.
              </p>
            )}
            {scoreCvss.isError && (
              <p className="mt-1 text-xs text-danger">That is not a valid CVSS v3.1 vector.</p>
            )}
          </div>
        </div>

        <Textarea
          label="Summary"
          rows={2}
          value={form.summary}
          onChange={(event) => setForm({ ...form, summary: event.target.value })}
        />
        <Textarea
          label="Reproduction"
          hint="Step by step. This is the part that makes a finding actionable."
          rows={4}
          value={form.reproduction}
          onChange={(event) => setForm({ ...form, reproduction: event.target.value })}
        />
        <Textarea
          label="Impact"
          rows={2}
          value={form.impact}
          onChange={(event) => setForm({ ...form, impact: event.target.value })}
        />
        <Textarea
          label="Remediation"
          rows={2}
          value={form.remediation}
          onChange={(event) => setForm({ ...form, remediation: event.target.value })}
        />
      </div>
    </Modal>
  );
}

function EvidenceModal({
  engagementId,
  finding,
  onClose,
}: {
  engagementId: string;
  finding: Finding;
  onClose: () => void;
}) {
  const add = useAddEvidence(engagementId, finding.id);
  // Re-read after attaching so the count in the title reflects what was just
  // added, rather than the stale row that opened the modal.
  const { data: fresh } = useFinding(finding.id);
  const [form, setForm] = useState({ kind: 'request_response', caption: '', content: '' });

  return (
    <Modal
      open
      onClose={onClose}
      title={`Attach evidence to ${finding.reference} (${fresh?.evidence.length ?? finding.evidence.length} so far)`}
      description="Inline text — a request/response pair, a command transcript, a log excerpt."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={add.isPending}
            disabled={!form.content.trim()}
            onClick={() =>
              add.mutate(
                {
                  kind: form.kind,
                  caption: form.caption.trim() || null,
                  content: form.content,
                },
                { onSuccess: () => onClose() },
              )
            }
          >
            Attach
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Select
          label="Kind"
          value={form.kind}
          onChange={(event) => setForm({ ...form, kind: event.target.value })}
        >
          {['request_response', 'command_output', 'log', 'note'].map((kind) => (
            <option key={kind} value={kind}>
              {kind.replace(/_/g, ' ')}
            </option>
          ))}
        </Select>
        <Input
          label="Caption"
          value={form.caption}
          onChange={(event) => setForm({ ...form, caption: event.target.value })}
        />
        <Textarea
          label="Content"
          rows={8}
          className="font-mono text-xs"
          value={form.content}
          onChange={(event) => setForm({ ...form, content: event.target.value })}
        />
      </div>
    </Modal>
  );
}

function FindingRow({ engagementId, finding }: { engagementId: string; finding: Finding }) {
  const [expanded, setExpanded] = useState(false);
  const [attaching, setAttaching] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const { can } = usePermission();
  const canWrite = can('finding:write');
  const canDelete = can('finding:delete');

  const setStatus = useSetFindingStatus(engagementId, finding.id);
  const retest = useRetestFinding(engagementId, finding.id);
  const remove = useDeleteFinding(engagementId);
  const updateFinding = useUpdateFinding(engagementId, finding.id);
  const removeEvidence = useRemoveEvidence(engagementId, finding.id);
  const [editingTitle, setEditingTitle] = useState(false);
  const [title, setTitle] = useState(finding.title);

  return (
    <>
      <div className="border-b border-subtle last:border-0">
        <div className="flex flex-wrap items-center gap-3 px-4 py-3">
          <button
            type="button"
            className="min-w-0 flex-1 text-left"
            onClick={() => setExpanded((value) => !value)}
            aria-expanded={expanded}
          >
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs text-faint">{finding.reference}</span>
              <span className="min-w-0 truncate font-medium">{finding.title}</span>
            </div>
          </button>

          <SeverityBadge severity={finding.severity} score={finding.cvss_score} />
          <FindingStatusBadge status={finding.status} />

          {finding.retest_result && (
            <Badge tone={finding.retest_result === 'passed' ? 'success' : 'danger'}>
              retest {finding.retest_result}
            </Badge>
          )}

          {canWrite && (
            <Select
              aria-label={`Status for ${finding.reference}`}
              className="w-40"
              value={finding.status}
              onChange={(event) => setStatus.mutate(event.target.value as FindingStatus)}
            >
              {FINDING_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {status.replace(/_/g, ' ')}
                </option>
              ))}
            </Select>
          )}
        </div>

        {expanded && (
          <div className="space-y-4 border-t border-subtle bg-surface-hover/40 px-4 py-4 text-sm">
            {editingTitle && (
              <div className="flex gap-2">
                <Input
                  aria-label="Finding title"
                  className="flex-1"
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                />
                <Button
                  size="sm"
                  variant="primary"
                  loading={updateFinding.isPending}
                  onClick={() =>
                    updateFinding.mutate(
                      { title: title.trim() },
                      { onSuccess: () => setEditingTitle(false) },
                    )
                  }
                >
                  Save
                </Button>
              </div>
            )}

            {finding.summary && <p className="text-muted">{finding.summary}</p>}

            {finding.reproduction && (
              <section>
                <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
                  Reproduction
                </h4>
                <pre className="overflow-x-auto whitespace-pre-wrap rounded-lg bg-surface-hover p-3 font-mono text-xs">
                  {finding.reproduction}
                </pre>
              </section>
            )}

            {finding.impact && (
              <section>
                <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">Impact</h4>
                <p className="text-muted">{finding.impact}</p>
              </section>
            )}

            {finding.remediation && (
              <section>
                <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
                  Remediation
                </h4>
                <p className="text-muted">{finding.remediation}</p>
              </section>
            )}

            {finding.cvss_vector && (
              <p className="font-mono text-xs text-faint">{finding.cvss_vector}</p>
            )}

            {finding.evidence.length > 0 && (
              <section>
                <h4 className="mb-2 text-xs font-medium uppercase tracking-wide text-faint">
                  Evidence ({finding.evidence.length})
                </h4>
                <ul className="space-y-2">
                  {finding.evidence.map((item) => (
                    <li key={item.id} className="rounded-lg border border-subtle p-3">
                      <div className="mb-1 flex items-center gap-2 text-xs text-faint">
                        <Badge tone="neutral">{item.kind.replace(/_/g, ' ')}</Badge>
                        {item.caption && <span>{item.caption}</span>}
                        {canWrite && (
                          <button
                            type="button"
                            aria-label={`Remove evidence ${item.id}`}
                            onClick={() => removeEvidence.mutate(item.id)}
                            className="ml-auto rounded p-1 text-faint transition-colors hover:bg-danger-soft hover:text-danger"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        )}
                      </div>
                      {item.content && (
                        <pre className="max-h-48 overflow-auto whitespace-pre-wrap font-mono text-xs text-muted">
                          {item.content}
                        </pre>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {canWrite && (
              <div className="flex flex-wrap gap-2 pt-1">
                <Button
                  size="sm"
                  leftIcon={<Paperclip className="h-3.5 w-3.5" />}
                  onClick={() => setAttaching(true)}
                >
                  Attach evidence
                </Button>
                <Button size="sm" onClick={() => setEditingTitle((value) => !value)}>
                  {editingTitle ? 'Cancel' : 'Rename'}
                </Button>
                <Button
                  size="sm"
                  loading={retest.isPending}
                  onClick={() => retest.mutate({ passed: true })}
                >
                  Retest passed
                </Button>
                <Button
                  size="sm"
                  loading={retest.isPending}
                  onClick={() => retest.mutate({ passed: false })}
                >
                  Retest failed
                </Button>
                {canDelete && (
                  <Button
                    size="sm"
                    variant="danger"
                    leftIcon={<Trash2 className="h-3.5 w-3.5" />}
                    onClick={() => setConfirmDelete(true)}
                  >
                    Delete
                  </Button>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {attaching && (
        <EvidenceModal
          engagementId={engagementId}
          finding={finding}
          onClose={() => setAttaching(false)}
        />
      )}

      <ConfirmDialog
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        onConfirm={() => remove.mutate(finding.id)}
        title={`Delete ${finding.reference}?`}
        description="The finding is soft-deleted; its evidence is retained."
        confirmLabel="Delete finding"
        destructive
      />
    </>
  );
}

// ------------------------------------------------------------------- targets

function TargetsCard({ engagementId, targets }: { engagementId: string; targets: Array<{ id: string; identifier: string; kind: string; criticality: string; in_scope: boolean }> }) {
  const { can } = usePermission();
  const canEdit = can('engagement:update');
  const add = useAddTarget(engagementId);
  const remove = useRemoveTarget(engagementId);
  const [identifier, setIdentifier] = useState('');

  return (
    <Card>
      <CardHeader>
        <CardTitle>Targets ({targets.length})</CardTitle>
      </CardHeader>
      <CardBody className="space-y-3">
        {targets.length === 0 && (
          <p className="text-sm text-faint">
            No assets recorded yet. Targets link findings to the thing that was tested.
          </p>
        )}

        <ul className="space-y-2">
          {targets.map((target) => (
            <li
              key={target.id}
              className="flex items-center justify-between gap-2 rounded-lg border border-subtle px-3 py-2 text-sm"
            >
              <div className="flex min-w-0 items-center gap-2">
                <TargetIcon className="h-3.5 w-3.5 shrink-0 text-faint" aria-hidden />
                <span className="truncate font-mono text-xs">{target.identifier}</span>
                <Badge tone="neutral">{target.kind}</Badge>
                {!target.in_scope && <Badge tone="warning">out of scope</Badge>}
              </div>
              {canEdit && (
                <button
                  type="button"
                  className="text-faint transition-colors hover:text-danger"
                  aria-label={`Remove ${target.identifier}`}
                  onClick={() => remove.mutate(target.id)}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </li>
          ))}
        </ul>

        {canEdit && (
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              if (!identifier.trim()) return;
              add.mutate(
                { identifier: identifier.trim() },
                { onSuccess: () => setIdentifier('') },
              );
            }}
          >
            <Input
              aria-label="New target"
              className="flex-1"
              placeholder="host, URL or CIDR"
              value={identifier}
              onChange={(event) => setIdentifier(event.target.value)}
            />
            <Button type="submit" loading={add.isPending} leftIcon={<Plus className="h-4 w-4" />}>
              Add
            </Button>
          </form>
        )}
      </CardBody>
    </Card>
  );
}

// ---------------------------------------------------------------------- page

export default function EngagementDetailPage() {
  const { engagementId } = useParams<{ engagementId: string }>();
  const [creating, setCreating] = useState(false);
  const [severityFilter, setSeverityFilter] = useState('');

  const { can } = usePermission();
  const canWrite = can('finding:write');
  const canUpdate = can('engagement:update');

  const { data: engagement, isLoading, error, refetch } = useEngagement(engagementId);
  const { data: stats } = useEngagementStatistics(engagementId);
  const { data: findings } = useFindings(engagementId, {
    severity: severityFilter || undefined,
    page_size: 100,
  });
  const setStatus = useSetEngagementStatus(engagementId ?? '');
  const updateEngagement = useUpdateEngagement(engagementId ?? '');
  const deleteEngagement = useDeleteEngagement();
  const [renaming, setRenaming] = useState(false);
  const [engagementName, setEngagementName] = useState('');
  const [confirmDeleteEngagement, setConfirmDeleteEngagement] = useState(false);

  if (isLoading) return <Skeleton className="h-64 w-full" />;
  if (error) return <ErrorState description={error.message} onRetry={() => void refetch()} />;
  if (!engagement) return null;

  return (
    <>
      <PageHeader
        breadcrumbs={[{ label: 'Engagements', to: '/engagements' }, { label: engagement.name }]}
        title={engagement.name}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <EngagementStatusBadge status={engagement.status} />
            {engagement.client_name && <span>{engagement.client_name}</span>}
            {engagement.starts_on && (
              <span className="text-faint">
                {formatDate(engagement.starts_on)}
                {engagement.ends_on ? ` → ${formatDate(engagement.ends_on)}` : ''}
              </span>
            )}
          </span>
        }
        actions={
          <>
            {canUpdate &&
              NEXT_STATUS[engagement.status].map((next) => (
                <Button
                  key={next}
                  variant={next === 'cancelled' ? 'ghost' : 'secondary'}
                  loading={setStatus.isPending}
                  onClick={() => setStatus.mutate(next)}
                >
                  Move to {next}
                </Button>
              ))}
            {canUpdate && (
              <Button
                variant="ghost"
                onClick={() => {
                  setEngagementName(engagement.name);
                  setRenaming(true);
                }}
              >
                Rename
              </Button>
            )}
            {canUpdate && (
              <Button
                variant="ghost"
                leftIcon={<Trash2 className="h-4 w-4" />}
                onClick={() => setConfirmDeleteEngagement(true)}
              >
                Delete
              </Button>
            )}
            {canWrite && (
              <Button
                variant="primary"
                leftIcon={<Plus className="h-4 w-4" />}
                onClick={() => setCreating(true)}
              >
                Record finding
              </Button>
            )}
          </>
        }
      />

      {stats && (
        <div className="mb-6 space-y-4">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Findings" value={stats.total_findings} />
            <Stat label="Open" value={stats.open_findings} />
            <Stat label="Targets" value={stats.targets} />
            <Stat
              label="Risk score"
              value={stats.risk_score}
              hint="Weighted: critical 10, high 6, medium 3, low 1"
            />
          </div>
          <SeverityBar counts={stats.by_severity} />
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
        <Card>
          <CardHeader>
            <CardTitle>Findings</CardTitle>
            <Select
              aria-label="Filter by severity"
              className="w-36"
              value={severityFilter}
              onChange={(event) => setSeverityFilter(event.target.value)}
            >
              <option value="">All severities</option>
              {SEVERITY_ORDER.map((severity) => (
                <option key={severity} value={severity}>
                  {severity}
                </option>
              ))}
            </Select>
          </CardHeader>

          {findings && findings.items.length === 0 ? (
            <CardBody>
              <EmptyState
                icon={<AlertTriangle className="h-6 w-6" />}
                title={severityFilter ? 'No findings at this severity' : 'No findings recorded'}
                description={
                  severityFilter
                    ? 'Clear the filter to see everything.'
                    : 'Record what you discover as you go — the report is generated from these.'
                }
              />
            </CardBody>
          ) : (
            <div>
              {findings?.items.map((finding) => (
                <FindingRow
                  key={finding.id}
                  engagementId={engagement.id}
                  finding={finding}
                />
              ))}
            </div>
          )}
        </Card>

        <div className="space-y-6">
          <TargetsCard engagementId={engagement.id} targets={engagement.targets} />

          <Card>
            <CardHeader>
              <CardTitle>Scope</CardTitle>
            </CardHeader>
            <CardBody className="space-y-4 text-sm">
              <section>
                <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
                  In scope
                </h4>
                {engagement.scope_in.length ? (
                  <ul className="space-y-1 font-mono text-xs text-muted">
                    {engagement.scope_in.map((entry) => (
                      <li key={entry}>{entry}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-faint">Not defined.</p>
                )}
              </section>

              <section>
                <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
                  Explicitly out of scope
                </h4>
                {engagement.scope_out.length ? (
                  <ul className="space-y-1 font-mono text-xs text-muted">
                    {engagement.scope_out.map((entry) => (
                      <li key={entry}>{entry}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-faint">Nothing excluded.</p>
                )}
              </section>

              {engagement.rules_of_engagement && (
                <section>
                  <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-faint">
                    Rules of engagement
                  </h4>
                  <p className="whitespace-pre-wrap text-xs text-muted">
                    {engagement.rules_of_engagement}
                  </p>
                </section>
              )}
            </CardBody>
          </Card>

          <Card>
            <CardBody className="flex items-start gap-3 text-xs text-faint">
              <Crosshair className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              <p>
                An engagement cannot be completed while findings are still open. Triage each one
                as remediated, accepted risk, a false positive or a duplicate first.
              </p>
            </CardBody>
          </Card>
        </div>
      </div>

      <Modal
        open={renaming}
        onClose={() => setRenaming(false)}
        title="Rename engagement"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setRenaming(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={updateEngagement.isPending}
              disabled={!engagementName.trim()}
              onClick={() =>
                updateEngagement.mutate(
                  { name: engagementName.trim() },
                  { onSuccess: () => setRenaming(false) },
                )
              }
            >
              Save
            </Button>
          </>
        }
      >
        <Input
          label="Name"
          value={engagementName}
          onChange={(event) => setEngagementName(event.target.value)}
        />
      </Modal>

      <ConfirmDialog
        open={confirmDeleteEngagement}
        onClose={() => setConfirmDeleteEngagement(false)}
        onConfirm={() => {
          deleteEngagement.mutate(engagement.id);
          setConfirmDeleteEngagement(false);
        }}
        title={`Delete '${engagement.name}'?`}
        description="Soft-deleted. Findings and evidence are retained but the engagement disappears from the list."
        confirmLabel="Delete engagement"
        destructive
        loading={deleteEngagement.isPending}
      />

      {engagementId && (
        <NewFindingModal
          engagementId={engagementId}
          open={creating}
          onClose={() => setCreating(false)}
        />
      )}
    </>
  );
}
