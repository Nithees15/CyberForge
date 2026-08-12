// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The lab's objective and its self-check.
 *
 * A lab that can state what it wants and grade its own answer is the difference
 * between a running container and an exercise. Both live in `lab.config`:
 * `brief_markdown` and `success_check`. A lab with neither renders nothing.
 *
 * The one distinction this panel exists to keep visible is that an
 * **unverifiable** result is neither a pass nor a failure. A missing or
 * malformed check is an authoring mistake, and showing it as "wrong" would tell
 * the learner they failed at something the platform never actually asked.
 */

import { useState } from 'react';
import { CheckCircle2, CircleHelp, Flag, Target, XCircle } from 'lucide-react';
import type { Lab, SuccessCheck, VerifyResult } from '@cyberforge/shared-types';

import { Badge, Button, Card, CardBody, CardHeader, CardTitle, Input } from '@/components/ui';
import { Markdown } from '@/components/ui/Markdown';
import { useVerifyLab } from '@/hooks/use-labs';

function readBrief(config: Record<string, unknown>): string | null {
  const brief = config.brief_markdown;
  return typeof brief === 'string' && brief.trim() ? brief : null;
}

function readCheck(config: Record<string, unknown>): SuccessCheck | null {
  const check = config.success_check;
  if (!check || typeof check !== 'object') return null;
  const type = (check as SuccessCheck).type;
  return type ? (check as SuccessCheck) : null;
}

const CHECK_SUMMARY: Record<SuccessCheck['type'], string> = {
  http: 'An HTTP probe runs inside the lab and checks the response.',
  tcp: 'A TCP connect runs inside the lab and checks the port answers.',
  flag: 'Submit the flag you recovered. It is compared in constant time.',
  container: 'The named service must be running.',
};

export interface LabBriefProps {
  lab: Lab;
}

export function LabBrief({ lab }: LabBriefProps) {
  const config = (lab.config ?? {}) as Record<string, unknown>;
  const brief = readBrief(config);
  const check = readCheck(config);
  const verify = useVerifyLab(lab.id);
  const [answer, setAnswer] = useState('');
  const [result, setResult] = useState<VerifyResult | null>(null);

  if (!brief && !check) return null;

  const needsAnswer = check?.type === 'flag';
  // Verification probes a live lab. Offering the button against a stopped one
  // produces a confusing "not yet" for a lab that was never given the chance.
  const runnable = lab.status === 'running';

  return (
    <Card>
      <CardHeader className="flex items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2">
          <Target className="h-4 w-4 text-accent" aria-hidden />
          Brief
        </CardTitle>
        {check && <Badge tone="neutral">{check.type} check</Badge>}
      </CardHeader>

      <CardBody className="space-y-4">
        {brief && <Markdown>{brief}</Markdown>}

        {check && (
          <div className="rounded-lg border border-subtle bg-surface-raised p-3">
            <p className="mb-2 flex items-center gap-1.5 text-xs text-muted">
              <Flag className="h-3.5 w-3.5 text-faint" aria-hidden />
              {CHECK_SUMMARY[check.type]}
            </p>

            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                verify.mutate(needsAnswer ? answer : undefined, { onSuccess: setResult });
              }}
            >
              {needsAnswer && (
                <Input
                  value={answer}
                  onChange={(event) => setAnswer(event.target.value)}
                  placeholder="CYBERFORGE{…}"
                  aria-label="Flag"
                  className="font-mono"
                  // A pasted flag usually carries a trailing newline; the server
                  // strips surrounding whitespace rather than calling it wrong.
                  autoComplete="off"
                  spellCheck={false}
                />
              )}
              <Button
                type="submit"
                size="sm"
                variant="primary"
                loading={verify.isPending}
                disabled={!runnable || (needsAnswer && !answer.trim())}
              >
                Verify
              </Button>
            </form>

            {!runnable && (
              <p className="mt-2 text-xs text-faint">
                Start the lab first — the check runs against the live services.
              </p>
            )}

            {result && <VerifyVerdict result={result} />}
          </div>
        )}
      </CardBody>
    </Card>
  );
}

function VerifyVerdict({ result }: { result: VerifyResult }) {
  const tone = result.unverifiable
    ? { icon: CircleHelp, className: 'text-faint', label: 'Could not verify' }
    : result.passed
      ? { icon: CheckCircle2, className: 'text-success', label: 'Objective met' }
      : { icon: XCircle, className: 'text-warning', label: 'Not yet' };
  const Icon = tone.icon;

  return (
    <div className="mt-3 space-y-1" role="status" aria-live="polite">
      <p className={`flex items-center gap-1.5 text-xs font-medium ${tone.className}`}>
        <Icon className="h-3.5 w-3.5" aria-hidden />
        {tone.label}
      </p>
      <p className="text-xs text-muted">{result.detail}</p>
      {result.hint && !result.passed && (
        <p className="text-xs text-faint">
          <span className="font-medium">Hint:</span> {result.hint}
        </p>
      )}
    </div>
  );
}
