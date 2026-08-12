// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { Link } from 'react-router-dom';
import { Compass } from 'lucide-react';

import { Button, EmptyState } from '@/components/ui';

export default function NotFoundPage() {
  return (
    <div className="flex min-h-[60vh] items-center justify-center">
      <EmptyState
        icon={<Compass className="h-6 w-6" />}
        title="Page not found"
        description="That route doesn't exist. It may have been renamed, or the link may be out of date."
        action={
          <Link to="/">
            <Button variant="primary">Back to the dashboard</Button>
          </Link>
        }
      />
    </div>
  );
}
