// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Send captured output to an engagement finding.
 *
 * The two halves of CyberForge — running labs and writing up engagements — have
 * had no path between them. Evidence for a finding had to be copied out of the
 * console by hand and pasted into a form on another page, which is exactly the
 * step where a transcript loses its command, its exit code, or the container it
 * came from.
 *
 * Nothing new is needed server-side: `POST /findings/{id}/evidence` already
 * accepts inline content with a language hint.
 */

import { useEffect, useState } from 'react';

import { Button, Modal, Select, Textarea } from '@/components/ui';
import { Input } from '@/components/ui';
import { useAddEvidence, useEngagements, useFindings } from '@/hooks/use-engagements';

export function CaptureEvidenceModal({
  open,
  onClose,
  content,
  defaultCaption,
}: {
  open: boolean;
  onClose: () => void;
  /** The transcript to attach, already formatted. */
  content: string;
  defaultCaption: string;
}) {
  const [engagementId, setEngagementId] = useState('');
  const [findingId, setFindingId] = useState('');
  const [caption, setCaption] = useState(defaultCaption);
  const [body, setBody] = useState(content);

  const { data: engagements } = useEngagements({ page_size: 100 });
  const { data: findings } = useFindings(engagementId || undefined, { page_size: 100 });
  const addEvidence = useAddEvidence(engagementId, findingId);

  // Re-seed each time it opens, so a second capture does not carry the previous
  // transcript or a finding chosen for something else.
  useEffect(() => {
    if (!open) return;
    setBody(content);
    setCaption(defaultCaption);
    setEngagementId('');
    setFindingId('');
  }, [open, content, defaultCaption]);

  // Choosing a different engagement invalidates the finding beneath it.
  useEffect(() => setFindingId(''), [engagementId]);

  const submit = () => {
    addEvidence.mutate(
      {
        kind: 'command_output',
        caption: caption.trim() || null,
        content: body,
        // Renders as a console transcript in the report rather than prose.
        content_language: 'console',
      },
      { onSuccess: onClose },
    );
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Attach as evidence"
      description="Adds this output to a finding in one of your engagements."
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={addEvidence.isPending}
            disabled={!findingId || !body.trim()}
            onClick={submit}
          >
            Attach
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Select
          label="Engagement"
          value={engagementId}
          onChange={(event) => setEngagementId(event.target.value)}
        >
          <option value="">Choose an engagement…</option>
          {engagements?.items.map((engagement) => (
            <option key={engagement.id} value={engagement.id}>
              {engagement.name}
            </option>
          ))}
        </Select>

        <Select
          label="Finding"
          hint={
            engagementId && !findings?.items.length
              ? 'This engagement has no findings yet — record one first.'
              : undefined
          }
          value={findingId}
          disabled={!engagementId}
          onChange={(event) => setFindingId(event.target.value)}
        >
          <option value="">Choose a finding…</option>
          {findings?.items.map((finding) => (
            <option key={finding.id} value={finding.id}>
              {finding.reference ? `${finding.reference} — ` : ''}
              {finding.title}
            </option>
          ))}
        </Select>

        <Input
          label="Caption"
          value={caption}
          onChange={(event) => setCaption(event.target.value)}
          placeholder="What does this output show?"
        />

        <Textarea
          label="Content"
          hint="Editable — trim anything irrelevant before attaching."
          value={body}
          onChange={(event) => setBody(event.target.value)}
          rows={10}
          className="font-mono text-xs"
        />
      </div>
    </Modal>
  );
}
