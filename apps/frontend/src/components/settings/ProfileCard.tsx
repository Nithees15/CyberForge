// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Your own profile.
 *
 * Username and role are read-only here: a username change would break every
 * audit record that denormalised it, and a role is granted by an administrator
 * rather than chosen. Both are shown so the page answers "who am I" completely.
 */

import { useEffect, useState } from 'react';
import { UserCircle } from 'lucide-react';

import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CardTitle,
  Input,
  KeyValue,
  Skeleton,
  Textarea,
} from '@/components/ui';
import { useMyProfile, useUpdateMyProfile } from '@/hooks/use-control';
import { formatRelativeTime } from '@/lib/utils';

export function ProfileCard() {
  const { data: profile, isLoading } = useMyProfile();
  const update = useUpdateMyProfile();

  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [bio, setBio] = useState('');

  // Seed once per profile identity, not on every refetch. Depending on the
  // query object meant an unrelated `users.all` invalidation — an admin
  // changing someone else's role, for instance — reset these fields while they
  // were being typed into.
  useEffect(() => {
    if (!profile) return;
    setFullName(profile.full_name ?? '');
    setEmail(profile.email);
    setBio(profile.bio ?? '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile?.id]);

  if (isLoading) return <Skeleton className="h-56 w-full" />;
  if (!profile) return null;

  const dirty =
    fullName !== (profile.full_name ?? '') ||
    email !== profile.email ||
    bio !== (profile.bio ?? '');

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <UserCircle className="h-4 w-4" aria-hidden /> Profile
        </CardTitle>
        {dirty && (
          <Button
            size="sm"
            variant="primary"
            loading={update.isPending}
            onClick={() =>
              update.mutate({
                full_name: fullName.trim() || null,
                email: email.trim(),
                bio: bio.trim() || null,
              })
            }
          >
            Save
          </Button>
        )}
      </CardHeader>

      <CardBody className="space-y-4">
        <div className="flex flex-wrap gap-2">
          <Badge tone="accent">{profile.role}</Badge>
          {profile.is_superuser && <Badge tone="danger">superuser</Badge>}
          {profile.is_verified && <Badge tone="success">verified</Badge>}
        </div>

        <dl>
          <KeyValue label="Username">{profile.username}</KeyValue>
          <KeyValue label="Member since">{formatRelativeTime(profile.created_at)}</KeyValue>
          <KeyValue label="Labs owned">{profile.lab_count}</KeyValue>
          <KeyValue label="Active sessions">{profile.active_session_count}</KeyValue>
        </dl>

        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            label="Full name"
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
          />
          <Input
            label="Email"
            type="email"
            hint="Used for MFA enrolment labels and report attribution."
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </div>

        <Textarea
          label="Bio"
          rows={2}
          value={bio}
          onChange={(event) => setBio(event.target.value)}
          placeholder="Optional — shown alongside findings you record."
        />
      </CardBody>
    </Card>
  );
}
