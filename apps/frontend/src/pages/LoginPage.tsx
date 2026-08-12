// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { type FormEvent, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { KeyRound, Shield, User } from 'lucide-react';

import { Button, Card, Checkbox, Input } from '@/components/ui';
import { useLogin } from '@/hooks/use-auth';
import { useSSOProviders } from '@/hooks/use-enterprise';
import { ApiError } from '@/lib/api-client';
import { useAuthStore } from '@/lib/stores';

export default function LoginPage() {
  const user = useAuthStore((s) => s.user);
  const isInitializing = useAuthStore((s) => s.isInitializing);
  const location = useLocation();
  const login = useLogin();

  const [identifier, setIdentifier] = useState('');
  const [password, setPassword] = useState('');
  const [rememberMe, setRememberMe] = useState(false);
  const [mfaCode, setMfaCode] = useState('');
  const [needsMfa, setNeedsMfa] = useState(false);
  const { data: ssoProviders } = useSSOProviders();

  if (user) {
    const from = (location.state as { from?: string } | null)?.from;
    return <Navigate to={from && from !== '/login' ? from : '/'} replace />;
  }

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    login.mutate(
      {
        identifier: identifier.trim(),
        password,
        remember_me: rememberMe,
        ...(mfaCode.trim() ? { mfa_code: mfaCode.trim() } : {}),
      },
      {
        onError: (failure) => {
          // `mfa_required` means the password was correct — reveal the code
          // field rather than showing it to everyone up front, which would
          // leak which accounts have a second factor.
          if (failure instanceof ApiError && failure.code === 'mfa_required') {
            setNeedsMfa(true);
          }
        },
      },
    );
  };

  const error = login.error;
  // Distinguish "wrong password" from "the backend is down" — telling a user
  // their credentials are wrong when the API is unreachable wastes their time.
  const message =
    error instanceof ApiError && error.code === 'mfa_required'
      ? 'Enter the code from your authenticator to finish signing in.'
      : error instanceof ApiError
      ? error.status === 0 || error.isUnavailable
        ? 'Cannot reach the CyberForge API. Check that the backend is running.'
        : error.message
      : error
        ? 'Sign-in failed. Please try again.'
        : null;

  return (
    <div className="relative flex min-h-dvh items-center justify-center overflow-hidden bg-canvas px-4">
      <div className="cf-grid-bg absolute inset-0" aria-hidden />

      <div className="relative w-full max-w-sm">
        <div className="mb-7 text-center">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-accent-soft text-accent">
            <Shield className="h-6 w-6" aria-hidden />
          </div>
          <h1 className="text-xl font-semibold tracking-tight">CyberForge</h1>
          <p className="mt-1 text-sm text-muted">Local-first cybersecurity laboratory platform</p>
        </div>

        <Card className="p-6">
          <form onSubmit={onSubmit} className="space-y-4" noValidate>
            <Input
              label="Username or email"
              value={identifier}
              onChange={(event) => setIdentifier(event.target.value)}
              autoComplete="username"
              autoFocus
              required
              leftIcon={<User className="h-4 w-4" />}
              placeholder="admin"
            />

            <Input
              label="Password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
              leftIcon={<KeyRound className="h-4 w-4" />}
              placeholder="••••••••••••"
            />

            {needsMfa && (
              <Input
                label="Authentication code"
                hint="From your authenticator app, or one of your recovery codes."
                value={mfaCode}
                onChange={(event) => setMfaCode(event.target.value)}
                autoComplete="one-time-code"
                inputMode="numeric"
                autoFocus
                required
              />
            )}

            <Checkbox
              label="Keep me signed in"
              hint="Extends the session lifetime on this device."
              checked={rememberMe}
              onChange={(event) => setRememberMe(event.target.checked)}
            />

            {message && (
              <div role="alert" className="rounded-lg border border-danger/40 bg-danger-soft px-3 py-2">
                <p className="text-xs text-danger">{message}</p>
              </div>
            )}

            <Button
              type="submit"
              variant="primary"
              className="w-full"
              loading={login.isPending}
              disabled={!identifier.trim() || !password || (needsMfa && !mfaCode.trim())}
            >
              {needsMfa ? 'Verify and sign in' : 'Sign in'}
            </Button>
          </form>

          {ssoProviders && ssoProviders.length > 0 && (
            <div className="border-t border-subtle px-6 py-5">
              <p className="mb-3 text-center text-xs text-faint">or continue with</p>
              <div className="space-y-2">
                {ssoProviders.map((provider) => (
                  <Button
                    key={provider.slug}
                    variant="secondary"
                    className="w-full"
                    onClick={() => {
                      // A full navigation, not fetch: the provider redirects the
                      // browser and the callback sets session cookies.
                      window.location.href = `/api/v1/auth/sso/${provider.slug}/start`;
                    }}
                  >
                    {provider.name}
                  </Button>
                ))}
              </div>
            </div>
          )}
        </Card>

        {isInitializing && (
          <p className="mt-4 text-center text-xs text-faint">Checking for an existing session…</p>
        )}

        <p className="mt-6 text-center text-[0.6875rem] leading-relaxed text-faint">
          First run? The bootstrap administrator is created automatically —
          see <code className="text-muted">.env</code> for its credentials, and change the password
          immediately after signing in.
        </p>
      </div>
    </div>
  );
}
