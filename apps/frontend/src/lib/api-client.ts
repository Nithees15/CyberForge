// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * HTTP client for the CyberForge API.
 *
 * Responsibilities that live here so no component ever has to think about them:
 *
 * - **Token handling.** The access token is kept in memory only, never in
 *   `localStorage` (ADR-0006). The refresh token lives in an httpOnly cookie the
 *   client cannot read, which is the point.
 * - **Transparent refresh.** A 401 triggers one refresh attempt and a replay of
 *   the original request. Concurrent 401s share a single in-flight refresh, so a
 *   page with six queries does not fire six refreshes and trip the token-reuse
 *   detector.
 * - **CSRF.** The readable CSRF cookie is echoed in `X-CSRF-Token` on every
 *   unsafe method.
 * - **Error shaping.** Every failure becomes an `ApiError` carrying the parsed
 *   RFC 9457 problem document, so UI code has exactly one error type to handle.
 */

import type { ProblemDetail, TokenResponse } from '@cyberforge/shared-types';

const API_BASE = import.meta.env['VITE_API_BASE_URL'] ?? '';
const API_PREFIX = `${API_BASE}/api/v1`;

/** Exported so the SSE client can build the same URLs without a second copy. */
export const apiPrefix = API_PREFIX;

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

/** Paths that must never trigger the refresh-and-retry loop. */
const NO_RETRY_PATHS = ['/auth/login', '/auth/refresh', '/auth/register'];

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly problem: ProblemDetail;

  constructor(problem: ProblemDetail) {
    super(problem.detail || problem.title || 'Request failed');
    this.name = 'ApiError';
    this.status = problem.status;
    this.code = problem.code;
    this.problem = problem;
  }

  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  get isPermissionDenied(): boolean {
    return this.status === 403;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  get isConflict(): boolean {
    return this.status === 409;
  }

  get isValidation(): boolean {
    return this.status === 422;
  }

  get isRateLimited(): boolean {
    return this.status === 429;
  }

  /** True when the failure is a service being unavailable, not the caller's fault. */
  get isUnavailable(): boolean {
    return this.status === 502 || this.status === 503;
  }

  /** Field-level validation messages, keyed by field name. */
  get fieldErrors(): Record<string, string> {
    const errors: Record<string, string> = {};
    for (const entry of this.problem.errors ?? []) {
      errors[entry.field] = entry.message;
    }
    return errors;
  }
}

function readCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(^|;\\s*)${name}=([^;]*)`));
  return match?.[2] ? decodeURIComponent(match[2]) : null;
}

export interface RequestOptions {
  params?: Record<string, unknown> | undefined;
  signal?: AbortSignal | undefined;
  /** Skip the transparent refresh-and-retry (used by auth calls themselves). */
  skipAuthRetry?: boolean;
  headers?: Record<string, string>;
  /** Return the raw Response instead of parsing JSON (downloads). */
  raw?: boolean;
}

type UnauthorizedHandler = () => void;

class ApiClient {
  #accessToken: string | null = null;
  #refreshPromise: Promise<boolean> | null = null;
  #onUnauthorized: UnauthorizedHandler | null = null;

  setAccessToken(token: string | null): void {
    this.#accessToken = token;
  }

  getAccessToken(): string | null {
    return this.#accessToken;
  }

  /** Called when refresh fails and the session is genuinely over. */
  onUnauthorized(handler: UnauthorizedHandler | null): void {
    this.#onUnauthorized = handler;
  }

  #buildUrl(path: string, params?: Record<string, unknown>): string {
    const url = `${API_PREFIX}${path.startsWith('/') ? path : `/${path}`}`;
    if (!params) return url;

    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined || value === null || value === '') continue;
      if (Array.isArray(value)) {
        // Repeated keys, matching FastAPI's list-query convention.
        for (const item of value) {
          if (item !== undefined && item !== null && item !== '') search.append(key, String(item));
        }
      } else {
        search.append(key, String(value));
      }
    }
    const qs = search.toString();
    return qs ? `${url}?${qs}` : url;
  }

  #buildHeaders(method: string, body: unknown, extra?: Record<string, string>): Headers {
    const headers = new Headers(extra);
    // Tells the backend this is a browser session: it responds with httpOnly
    // refresh + CSRF cookies rather than a token in the body (ADR-0006).
    headers.set('X-Client-Type', 'web');
    headers.set('Accept', 'application/json');

    if (body !== undefined && !(body instanceof FormData)) {
      headers.set('Content-Type', 'application/json');
    }
    if (this.#accessToken) {
      headers.set('Authorization', `Bearer ${this.#accessToken}`);
    }
    if (!SAFE_METHODS.has(method)) {
      const csrf = readCookie('cyberforge_csrf');
      if (csrf) headers.set('X-CSRF-Token', csrf);
    }
    return headers;
  }

  async #parseProblem(response: Response, path: string): Promise<ProblemDetail> {
    try {
      const data = (await response.json()) as Partial<ProblemDetail>;
      if (data && typeof data === 'object' && 'code' in data) {
        return data as ProblemDetail;
      }
      return {
        type: 'about:blank',
        title: response.statusText || 'Request failed',
        status: response.status,
        detail: typeof data === 'object' ? JSON.stringify(data) : String(data),
        code: 'http_error',
        instance: path,
      };
    } catch {
      // Non-JSON error body (nginx 502 page, network-level failure, …).
      return {
        type: 'about:blank',
        title: response.statusText || 'Request failed',
        status: response.status,
        detail:
          response.status === 502 || response.status === 504
            ? 'The CyberForge API is not reachable. Check that the backend is running.'
            : `Request failed with status ${response.status}.`,
        code: 'http_error',
        instance: path,
      };
    }
  }

  /**
   * Refresh the access token.
   *
   * Deduplicated: several requests failing with 401 at once share one refresh.
   * Without this, each would present the same refresh cookie, and the second
   * would be treated as token reuse — logging the user out for being efficient.
   */
  async #refresh(): Promise<boolean> {
    if (this.#refreshPromise) return this.#refreshPromise;

    this.#refreshPromise = (async () => {
      try {
        const response = await fetch(`${API_PREFIX}/auth/refresh`, {
          method: 'POST',
          credentials: 'include',
          headers: this.#buildHeaders('POST', {}),
          body: JSON.stringify({}),
        });
        if (!response.ok) return false;
        const data = (await response.json()) as TokenResponse;
        this.#accessToken = data.access_token;
        return true;
      } catch {
        return false;
      } finally {
        // Cleared on the next tick so callers awaiting this promise all see the
        // same result before a new refresh can start.
        queueMicrotask(() => {
          this.#refreshPromise = null;
        });
      }
    })();

    return this.#refreshPromise;
  }

  async request<T>(
    method: string,
    path: string,
    body?: unknown,
    options: RequestOptions = {},
  ): Promise<T> {
    const url = this.#buildUrl(path, options.params);

    const send = (): Promise<Response> =>
      fetch(url, {
        method,
        credentials: 'include',
        headers: this.#buildHeaders(method, body, options.headers),
        body:
          body === undefined
            ? undefined
            : body instanceof FormData
              ? body
              : JSON.stringify(body),
        ...(options.signal ? { signal: options.signal } : {}),
      });

    let response: Response;
    try {
      response = await send();
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') throw error;
      throw new ApiError({
        type: 'about:blank',
        title: 'Network error',
        status: 0,
        detail: 'Could not reach the CyberForge API. Check your connection and that it is running.',
        code: 'network_error',
        instance: path,
      });
    }

    const retryable = !options.skipAuthRetry && !NO_RETRY_PATHS.some((p) => path.startsWith(p));
    if (response.status === 401 && retryable) {
      if (await this.#refresh()) {
        response = await send();
      } else {
        this.#accessToken = null;
        this.#onUnauthorized?.();
      }
    }

    if (options.raw) {
      if (!response.ok) throw new ApiError(await this.#parseProblem(response, path));
      return response as unknown as T;
    }

    if (!response.ok) {
      throw new ApiError(await this.#parseProblem(response, path));
    }

    if (response.status === 204 || response.headers.get('content-length') === '0') {
      return undefined as T;
    }

    const contentType = response.headers.get('content-type') ?? '';
    if (!contentType.includes('json')) {
      return (await response.text()) as unknown as T;
    }
    return (await response.json()) as T;
  }

  get<T>(path: string, params?: Record<string, unknown>, options?: RequestOptions): Promise<T> {
    return this.request<T>('GET', path, undefined, { ...options, params });
  }

  post<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>('POST', path, body ?? {}, options);
  }

  patch<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>('PATCH', path, body ?? {}, options);
  }

  put<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>('PUT', path, body ?? {}, options);
  }

  delete<T>(path: string, params?: Record<string, unknown>, options?: RequestOptions): Promise<T> {
    return this.request<T>('DELETE', path, undefined, { ...options, params });
  }

  /** Trigger a browser download for a binary or text endpoint. */
  async download(path: string, filename: string, params?: Record<string, unknown>): Promise<void> {
    const response = await this.request<Response>('GET', path, undefined, { params, raw: true });
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(objectUrl);
  }

  /**
   * Open an authenticated endpoint in a new tab.
   *
   * `window.open` cannot be used directly: the access token lives in memory and
   * travels as an `Authorization` header (ADR-0006), so a bare navigation sends
   * only cookies and the endpoint answers 401. Fetching the bytes here and
   * handing the tab an object URL keeps the request authenticated.
   *
   * The popup is opened *before* the await so it is still attributable to the
   * click; browsers block a window opened after an async gap.
   */
  async openInNewTab(path: string, params?: Record<string, unknown>): Promise<void> {
    const tab = window.open('', '_blank', 'noopener');
    try {
      const response = await this.request<Response>('GET', path, undefined, {
        params,
        raw: true,
      });
      const objectUrl = URL.createObjectURL(await response.blob());
      if (tab) {
        tab.location.href = objectUrl;
      } else {
        // Popup blocked — fall back to the current tab rather than failing
        // silently.
        window.location.href = objectUrl;
      }
      // Revoking immediately would race the tab's load; a minute is ample and
      // avoids leaking the blob for the life of the session.
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
    } catch (error) {
      tab?.close();
      throw error;
    }
  }

  /** Multipart upload. `Content-Type` is left unset so the browser adds the boundary. */
  async upload<T>(path: string, formData: FormData): Promise<T> {
    return this.request<T>('POST', path, formData);
  }
}

export const api = new ApiClient();

/** Extract a user-facing message from any thrown value. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return 'Something went wrong.';
}
