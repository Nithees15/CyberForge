// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, api, errorMessage } from './api-client';

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { 'content-type': 'application/json', ...(init.headers ?? {}) },
  });
}

function problemResponse(status: number, code: string, detail = 'failed'): Response {
  return new Response(
    JSON.stringify({
      type: `https://cyberforge.local/problems/${code}`,
      title: 'Error',
      status,
      detail,
      code,
    }),
    { status, headers: { 'content-type': 'application/problem+json' } },
  );
}

describe('ApiError', () => {
  it('classifies status codes', () => {
    const forbidden = new ApiError({
      type: 't',
      title: 'Denied',
      status: 403,
      detail: 'nope',
      code: 'permission_denied',
    });
    expect(forbidden.isPermissionDenied).toBe(true);
    expect(forbidden.isNotFound).toBe(false);

    const conflict = new ApiError({
      type: 't',
      title: 'Conflict',
      status: 409,
      detail: 'x',
      code: 'invalid_state_transition',
    });
    expect(conflict.isConflict).toBe(true);

    const unavailable = new ApiError({
      type: 't',
      title: 'Unavailable',
      status: 503,
      detail: 'x',
      code: 'docker_unavailable',
    });
    expect(unavailable.isUnavailable).toBe(true);
  });

  it('exposes field errors as a map', () => {
    const error = new ApiError({
      type: 't',
      title: 'Validation',
      status: 422,
      detail: 'bad',
      code: 'validation_error',
      errors: [
        { field: 'name', message: 'required', type: 'missing' },
        { field: 'image', message: 'invalid', type: 'value_error' },
      ],
    });
    expect(error.fieldErrors).toEqual({ name: 'required', image: 'invalid' });
  });
});

describe('api client', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockReset();
    api.setAccessToken(null);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('prefixes requests with the API version', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await api.get('/labs');
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/labs');
  });

  it('serialises query parameters and drops empty ones', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await api.get('/labs', { page: 2, q: '', missing: undefined, status: ['running', 'stopped'] });

    const url = fetchMock.mock.calls[0]?.[0] as string;
    expect(url).toContain('page=2');
    expect(url).not.toContain('q=');
    expect(url).not.toContain('missing');
    // Repeated keys, matching FastAPI's list-query convention.
    expect(url).toContain('status=running');
    expect(url).toContain('status=stopped');
  });

  it('sends the bearer token when one is set', async () => {
    api.setAccessToken('test-token');
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await api.get('/auth/me');

    const headers = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    expect(headers.get('Authorization')).toBe('Bearer test-token');
  });

  it('identifies itself as a browser client', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await api.get('/auth/me');

    const headers = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    // Tells the backend to reply with httpOnly cookies rather than a body token.
    expect(headers.get('X-Client-Type')).toBe('web');
  });

  it('echoes the CSRF cookie on unsafe methods only', async () => {
    document.cookie = 'cyberforge_csrf=csrf-value';

    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await api.post('/labs', { name: 'x' });
    const postHeaders = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    expect(postHeaders.get('X-CSRF-Token')).toBe('csrf-value');

    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await api.get('/labs');
    const getHeaders = (fetchMock.mock.calls[1]?.[1] as RequestInit).headers as Headers;
    expect(getHeaders.get('X-CSRF-Token')).toBeNull();
  });

  it('throws a typed ApiError from a problem document', async () => {
    fetchMock.mockResolvedValue(problemResponse(404, 'not_found', 'Lab does not exist'));

    const error = await api.get('/labs/missing').catch((thrown: unknown) => thrown);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 404,
      code: 'not_found',
      message: 'Lab does not exist',
    });
  });

  it('produces a helpful error for a non-JSON gateway failure', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response('<html>502 Bad Gateway</html>', {
        status: 502,
        headers: { 'content-type': 'text/html' },
      }),
    );

    await expect(api.get('/labs')).rejects.toMatchObject({
      status: 502,
      code: 'http_error',
    });
  });

  it('reports a network failure distinctly from an HTTP error', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await expect(api.get('/labs')).rejects.toMatchObject({
      status: 0,
      code: 'network_error',
    });
  });

  it('returns undefined for a 204', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await expect(api.delete('/labs/x')).resolves.toBeUndefined();
  });

  it('refreshes once on 401 and replays the request', async () => {
    fetchMock
      .mockResolvedValueOnce(problemResponse(401, 'unauthenticated'))
      .mockResolvedValueOnce(jsonResponse({ access_token: 'fresh-token' }))
      .mockResolvedValueOnce(jsonResponse({ id: 'lab-1' }));

    const result = await api.get<{ id: string }>('/labs/lab-1');

    expect(result).toEqual({ id: 'lab-1' });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[1]?.[0]).toBe('/api/v1/auth/refresh');
    expect(api.getAccessToken()).toBe('fresh-token');
  });

  it('does not retry the auth endpoints themselves', async () => {
    fetchMock.mockResolvedValueOnce(problemResponse(401, 'invalid_credentials'));

    await expect(api.post('/auth/login', { identifier: 'x', password: 'y' })).rejects.toThrowError(
      ApiError,
    );
    // Exactly one call — no refresh attempt, which would loop.
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('notifies the unauthorized handler when refresh fails', async () => {
    const onUnauthorized = vi.fn();
    api.onUnauthorized(onUnauthorized);

    fetchMock
      .mockResolvedValueOnce(problemResponse(401, 'unauthenticated'))
      .mockResolvedValueOnce(problemResponse(401, 'token_invalid'))
      .mockResolvedValueOnce(problemResponse(401, 'unauthenticated'));

    await expect(api.get('/labs')).rejects.toThrowError(ApiError);
    expect(onUnauthorized).toHaveBeenCalled();
    api.onUnauthorized(null);
  });

  it('does not set a JSON content-type for FormData', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    const form = new FormData();
    form.append('file', new Blob(['x']), 'x.txt');

    await api.upload('/storage/upload', form);

    const headers = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    // The browser must set it, so the multipart boundary is included.
    expect(headers.get('Content-Type')).toBeNull();
  });
});

describe('errorMessage', () => {
  it('extracts messages from every shape', () => {
    expect(
      errorMessage(
        new ApiError({ type: 't', title: 'T', status: 400, detail: 'bad input', code: 'bad_request' }),
      ),
    ).toBe('bad input');
    expect(errorMessage(new Error('plain error'))).toBe('plain error');
    expect(errorMessage('a string')).toBe('Something went wrong.');
  });
});
