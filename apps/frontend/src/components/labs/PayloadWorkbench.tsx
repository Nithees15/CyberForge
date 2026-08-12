// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Craft an HTTP request against a lab service, fire it, read the response.
 *
 * This is what "how do I access the player service" turned out to mean — a way
 * to poke the target, not a shell (ADR-0064). The request runs from inside the
 * lab, so an isolated lab is fully testable.
 */

import { useState } from 'react';
import { Send, Zap } from 'lucide-react';

import {
  Badge,
  Button,
  Card,
  CardBody,
  Input,
  Select,
  Textarea,
} from '@/components/ui';
import { usePayloads, useWorkbenchSend, type WorkbenchInput } from '@/hooks/use-workbench';
import type { Lab, WorkbenchResult } from '@cyberforge/shared-types';
import { humanize } from '@/lib/utils';

const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'];

export interface PayloadWorkbenchProps {
  lab: Lab;
}

export function PayloadWorkbench({ lab }: PayloadWorkbenchProps) {
  const send = useWorkbenchSend(lab.id);
  const { data: payloads } = usePayloads();
  const [result, setResult] = useState<WorkbenchResult | null>(null);

  const services = lab.services.map((service) => service.name);
  const [form, setForm] = useState<WorkbenchInput>({
    service_name: services[0] ?? '',
    method: 'GET',
    port: 80,
    path: '/',
    headers: {},
    body: '',
  });

  const set = (patch: Partial<WorkbenchInput>) => setForm((prev) => ({ ...prev, ...patch }));
  const running = lab.status === 'running';

  const fire = () => {
    send.mutate(
      { ...form, body: form.body || null },
      { onSuccess: setResult },
    );
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_1fr]">
      <Card>
        <CardBody className="space-y-3">
          {!running && (
            <p className="rounded-lg border border-subtle bg-surface-raised px-3 py-2 text-xs text-muted">
              Start the lab to send a request. It runs from inside the lab network.
            </p>
          )}

          <div className="grid grid-cols-[auto_1fr_auto] gap-2">
            <Select
              value={form.method}
              onChange={(event) => set({ method: event.target.value })}
              aria-label="Method"
              className="w-28"
            >
              {METHODS.map((method) => (
                <option key={method} value={method}>
                  {method}
                </option>
              ))}
            </Select>
            <Select
              value={form.service_name}
              onChange={(event) => set({ service_name: event.target.value })}
              aria-label="Service"
            >
              {services.map((service) => (
                <option key={service} value={service}>
                  {service}
                </option>
              ))}
            </Select>
            <Input
              type="number"
              value={form.port}
              onChange={(event) => set({ port: Number(event.target.value) })}
              aria-label="Port"
              className="w-24"
            />
          </div>

          <Input
            value={form.path}
            onChange={(event) => set({ path: event.target.value })}
            placeholder="/login.php?id=1"
            aria-label="Path"
            className="font-mono text-xs"
          />

          <Textarea
            value={form.body ?? ''}
            onChange={(event) => set({ body: event.target.value })}
            rows={4}
            placeholder="Request body (optional)"
            aria-label="Body"
            className="font-mono text-xs"
          />

          {payloads && payloads.length > 0 && (
            <div>
              <p className="mb-1.5 text-xs font-medium text-muted">
                <Zap className="mr-1 inline h-3 w-3 text-warning" aria-hidden />
                Payload library — click to insert into the path
              </p>
              <div className="flex flex-wrap gap-1.5">
                {payloads.slice(0, 12).map((entry) => (
                  <button
                    key={entry.id}
                    type="button"
                    title={`${entry.name}: ${entry.description ?? ''}`}
                    onClick={() => set({ path: form.path + entry.payload })}
                    className="rounded-full border border-subtle px-2 py-0.5 text-[0.625rem] text-faint hover:border-strong hover:text-muted"
                  >
                    {humanize(entry.category)}: {entry.name}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="flex justify-end border-t border-subtle pt-3">
            <Button
              variant="primary"
              loading={send.isPending}
              disabled={!running || !form.service_name}
              onClick={fire}
              leftIcon={<Send className="h-3.5 w-3.5" />}
            >
              Send
            </Button>
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardBody>
          {!result ? (
            <p className="py-8 text-center text-xs text-faint">
              The response appears here — status, headers and body.
            </p>
          ) : (
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <Badge
                  tone={
                    result.status_code >= 500
                      ? 'danger'
                      : result.status_code >= 400
                        ? 'warning'
                        : result.status_code >= 200
                          ? 'success'
                          : 'neutral'
                  }
                >
                  {result.status_code || (result.reachable ? 'reachable' : 'no response')}
                </Badge>
                <span className="text-xs text-faint">{result.body_bytes} bytes</span>
              </div>

              {Object.keys(result.headers).length > 0 && (
                <details className="text-xs">
                  <summary className="cursor-pointer text-muted">Response headers</summary>
                  <pre className="mt-1 overflow-x-auto rounded-lg bg-surface-raised p-2 font-mono text-[0.6875rem]">
                    {Object.entries(result.headers)
                      .map(([key, value]) => `${key}: ${value}`)
                      .join('\n')}
                  </pre>
                </details>
              )}

              <pre className="max-h-96 overflow-auto rounded-lg border border-subtle bg-surface-raised p-2 font-mono text-[0.6875rem] text-content">
                {result.body || '(empty body)'}
              </pre>
              {result.truncated && (
                <p className="text-[0.625rem] text-faint">Response truncated at the capture limit.</p>
              )}
            </div>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
