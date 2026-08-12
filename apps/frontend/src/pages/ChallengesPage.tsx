// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useMemo, useState } from 'react';
import { CheckCircle2, Flag, Lightbulb, Trophy } from 'lucide-react';

import { PageHeader } from '@/components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  EmptyState,
  ErrorState,
  Input,
  Modal,
  Skeleton,
} from '@/components/ui';
import { TabBar, TabPanel } from '@/components/ui/controls';
import {
  useChallenges,
  useHints,
  useScoreboard,
  useSubmitFlag,
  useUnlockHint,
} from '@/hooks/use-challenges';
import type { Challenge } from '@cyberforge/shared-types';
import { humanize } from '@/lib/utils';

type Tab = 'challenges' | 'scoreboard';

export default function ChallengesPage() {
  const [tab, setTab] = useState<Tab>('challenges');
  const [selected, setSelected] = useState<Challenge | null>(null);

  const tabs = [
    { id: 'challenges' as const, label: 'Challenges' },
    { id: 'scoreboard' as const, label: 'Scoreboard' },
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Challenges"
        description="Solve tasks, submit flags, climb the board. A flag is never shown to you — that is the point."
      />

      <TabBar idBase="ctf" active={tab} onChange={setTab} tabs={tabs} />

      <TabPanel idBase="ctf" id={tab}>
        {tab === 'challenges' ? (
          <ChallengeGrid onOpen={setSelected} />
        ) : (
          <ScoreboardPanel />
        )}
      </TabPanel>

      <ChallengeModal challenge={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

function ChallengeGrid({ onOpen }: { onOpen: (challenge: Challenge) => void }) {
  const { data, isLoading, isError, refetch } = useChallenges();

  const byCategory = useMemo(() => {
    const groups = new Map<string, Challenge[]>();
    for (const challenge of data ?? []) {
      const list = groups.get(challenge.category) ?? [];
      list.push(challenge);
      groups.set(challenge.category, list);
    }
    return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [data]);

  if (isLoading) return <Skeleton className="h-64" />;
  if (isError) return <ErrorState title="Could not load challenges" onRetry={() => void refetch()} />;
  if (!data?.length) {
    return (
      <Card>
        <EmptyState
          icon={<Flag className="h-6 w-6" />}
          title="No challenges yet"
          description="An instructor publishes challenges here. Once one is live, it appears in its category."
        />
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      {byCategory.map(([category, challenges]) => (
        <div key={category}>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-faint">
            {humanize(category)}
          </h2>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {challenges.map((challenge) => (
              <button
                key={challenge.id}
                type="button"
                onClick={() => onOpen(challenge)}
                className="rounded-xl border border-subtle bg-surface p-4 text-left transition-colors hover:border-strong"
              >
                <div className="mb-1 flex items-start justify-between gap-2">
                  <span className="text-sm font-semibold">{challenge.name}</span>
                  {challenge.solved && (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-success" aria-label="Solved" />
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={challenge.solved ? 'success' : 'accent'}>
                    {challenge.current_points} pts
                  </Badge>
                  <Badge tone="neutral">{humanize(challenge.difficulty)}</Badge>
                  <span className="text-[0.625rem] text-faint">
                    {challenge.solves} solve{challenge.solves === 1 ? '' : 's'}
                  </span>
                </div>
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

function ChallengeModal({
  challenge,
  onClose,
}: {
  challenge: Challenge | null;
  onClose: () => void;
}) {
  const [answer, setAnswer] = useState('');
  const submit = useSubmitFlag(challenge?.id ?? '');
  const { data: hints } = useHints(challenge?.id);
  const unlock = useUnlockHint(challenge?.id ?? '');

  if (!challenge) return null;

  return (
    <Modal open onClose={onClose} title={challenge.name} size="lg">
      <div className="space-y-4">
        <div className="flex flex-wrap gap-1.5">
          <Badge tone="accent">{challenge.current_points} pts</Badge>
          <Badge tone="neutral">{humanize(challenge.category)}</Badge>
          <Badge tone="neutral">{humanize(challenge.difficulty)}</Badge>
          {challenge.flag_mode === 'per_instance' && (
            <Badge tone="info">per-player flag</Badge>
          )}
        </div>

        {challenge.description && (
          <p className="whitespace-pre-line text-sm leading-relaxed text-muted">
            {challenge.description}
          </p>
        )}

        {hints && hints.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-medium text-muted">Hints</p>
            {hints.map((hint) => (
              <div
                key={hint.id}
                className="flex items-start gap-2 rounded-lg border border-subtle bg-surface-raised p-2.5"
              >
                <Lightbulb className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" aria-hidden />
                {hint.unlocked ? (
                  <p className="text-xs text-muted">{hint.body}</p>
                ) : (
                  <div className="flex flex-1 items-center justify-between gap-2">
                    <span className="text-xs text-faint">Locked</span>
                    <Button size="sm" variant="ghost" onClick={() => unlock.mutate(hint.id)}>
                      Unlock (−{hint.cost} pts)
                    </Button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {challenge.solved ? (
          <div className="flex items-center gap-2 rounded-lg border border-success/40 bg-success-soft px-3 py-2.5">
            <CheckCircle2 className="h-4 w-4 text-success" aria-hidden />
            <span className="text-sm text-success">Solved.</span>
          </div>
        ) : (
          <form
            className="flex items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              submit.mutate(answer, { onSuccess: (result) => result.correct && onClose() });
            }}
          >
            <Input
              label="Flag"
              value={answer}
              onChange={(event) => setAnswer(event.target.value)}
              placeholder="CYBERFORGE{…}"
              className="flex-1 font-mono"
              autoComplete="off"
              spellCheck={false}
            />
            <Button
              type="submit"
              variant="primary"
              loading={submit.isPending}
              disabled={!answer.trim()}
            >
              Submit
            </Button>
          </form>
        )}

        {challenge.max_attempts > 0 && !challenge.solved && (
          <p className="text-xs text-faint">
            {challenge.attempts_used} of {challenge.max_attempts} attempts used.
          </p>
        )}
      </div>
    </Modal>
  );
}

function ScoreboardPanel() {
  const { data, isLoading, isError, refetch } = useScoreboard();

  if (isLoading) return <Skeleton className="h-64" />;
  if (isError) return <ErrorState title="Could not load the scoreboard" onRetry={() => void refetch()} />;

  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle className="flex items-center gap-2">
          <Trophy className="h-4 w-4 text-warning" aria-hidden /> Scoreboard
        </CardTitle>
        {data?.frozen && (
          // Shown, because a frozen board that has silently stopped updating is
          // indistinguishable from one where nobody is scoring.
          <Badge tone="info">frozen</Badge>
        )}
      </CardHeader>
      <CardBody className="p-0">
        {!data?.entries.length ? (
          <EmptyState
            icon={<Trophy className="h-6 w-6" />}
            title="No solves yet"
            description="The first solve puts someone on the board."
          />
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-subtle text-[0.625rem] uppercase tracking-wide text-faint">
              <tr>
                <th className="px-4 py-2.5 font-medium">#</th>
                <th className="px-4 py-2.5 font-medium">Player</th>
                <th className="px-4 py-2.5 text-right font-medium">Points</th>
                <th className="px-4 py-2.5 text-right font-medium">Solves</th>
              </tr>
            </thead>
            <tbody>
              {data.entries.map((entry) => (
                <tr key={entry.user_id} className="border-b border-subtle last:border-0">
                  <td className="px-4 py-2.5 font-mono text-xs text-faint">{entry.rank}</td>
                  <td className="px-4 py-2.5">{entry.username}</td>
                  <td className="px-4 py-2.5 text-right font-mono">
                    {entry.points}
                    {entry.hint_cost > 0 && (
                      <span className="ml-1 text-[0.625rem] text-faint">
                        (−{entry.hint_cost})
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-right font-mono text-muted">{entry.solves}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </CardBody>
    </Card>
  );
}
