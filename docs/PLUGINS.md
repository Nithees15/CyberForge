# Plugins

A plugin extends CyberForge with API routes, dashboard widgets, frontend pages,
themes and lab templates.

Start by copying `plugins/hello-cyberforge/` — it exercises every extension
point and is a working, installable reference.

---

## Read this first

**Plugins are trusted code.** An enabled plugin is imported into the backend
process and runs with its full privileges: database, filesystem, network. There
is **no sandbox**, and this documentation does not pretend otherwise.

What *is* enforced (ADR-0013):

- Plugin paths are resolved (following symlinks) and must stay inside
  `CYBERFORGE_PLUGINS_DIR`.
- Installing only *registers* a plugin. Only enabling imports its code.
- Modules load under `cyberforge_plugins.*` and cannot shadow application modules.
- Routers mount under `/api/v1/plugins/{slug}` and cannot shadow core routes.
- A manifest declaring a capability it does not back is rejected before any import.
- A mismatched major plugin-API version is marked `incompatible`, not loaded.

Install a plugin with the same care you would give a Python package added to
your backend.

---

## Anatomy

```
plugins/my-plugin/
├── cyberforge.plugin.json   # the manifest — required
├── backend.py               # optional Python module
└── README.md
```

### Manifest

```json
{
  "slug": "my-plugin",
  "name": "My Plugin",
  "version": "1.0.0",
  "api_version": "1.0",
  "description": "What it does.",
  "author": "You",
  "license": "MIT",

  "capabilities": ["backend_module", "routes", "widget", "lab_template"],

  "backend_module": "backend",
  "routes": { "mount_path": "", "router_attribute": "api" },

  "widgets": [
    { "id": "my-widget", "title": "My widget",
      "component": "MyWidget", "default_size": "medium" }
  ],

  "lab_templates": [
    { "slug": "my-lab", "name": "My Lab", "category": "web",
      "difficulty": "beginner",
      "spec": { "name": "My Lab",
                "services": [{ "name": "web", "image": "nginx:1.27-alpine" }] } }
  ],

  "settings_schema": {
    "type": "object",
    "properties": { "greeting": { "type": "string", "default": "Hello" } }
  },
  "default_settings": { "greeting": "Hello" }
}
```

**`capabilities` must match what you actually declare.** Listing `routes`
without a `routes` block is a validation error, not a silent no-op — that
authoring mistake would otherwise fail invisibly at load time.

`slug` must be lowercase alphanumeric with hyphens; `version` must be semver.

| Capability | Requires |
| ---------- | -------- |
| `backend_module` | `backend_module` |
| `routes` | `routes` block **and** `backend_module` |
| `widget` | non-empty `widgets` |
| `frontend_page` | non-empty `pages` |
| `theme` | non-empty `themes` |
| `lab_template` | non-empty `lab_templates` |
| `auth_provider`, `monitoring` | reserved; declared but not yet consumed |

---

## Backend

```python
# plugins/my-plugin/backend.py
from typing import Annotated, Any

from fastapi import Depends

from cyberforge_sdk import (
    CurrentUser, DbSession, NotFound, Permission,
    PluginContext, require_permission, router,
)

api = router()
_settings: dict[str, Any] = {}


@api.get("/hello", summary="Greeting")
async def hello(user: CurrentUser) -> dict[str, str]:
    return {"message": _settings.get("greeting", "Hello"), "to": user.display_name}


@api.get("/labs/count")
async def lab_count(
    session: DbSession,
    user: CurrentUser,
    _: Annotated[object, Depends(require_permission(Permission.LAB_READ))],
) -> dict[str, int]:
    from app.repositories.lab import LabRepository
    return {"total": await LabRepository(session).count()}


def register(ctx: PluginContext) -> None:
    global _settings
    _settings = dict(ctx.settings)
    ctx.register_router(api)
    ctx.logger.info("my_plugin_ready", version=ctx.manifest.version)
```

`register(context)` is called once, when the plugin is enabled.

### The context

| Member | Purpose |
| ------ | ------- |
| `ctx.slug`, `ctx.manifest`, `ctx.path` | Identity |
| `ctx.settings`, `ctx.setting(key, default)` | Configuration |
| `ctx.logger` | Structured logger; inherits the request id automatically |
| `ctx.register_router(router)` | Contribute API routes |
| `ctx.register_widget/page/theme/lab_template(...)` | Contribute frontend pieces |

Deliberately narrow: no database session, no request object. Plugin endpoints
obtain those through normal FastAPI dependencies, which is what makes them
authenticated and authorised exactly like core endpoints. There is no
unauthenticated shortcut exported by the SDK.

### Dependencies and errors

```python
from cyberforge_sdk import CurrentUser, OptionalUser, DbSession, Pagination
from cyberforge_sdk import NotFound, BadRequest, Conflict, PermissionDenied
```

Raising an SDK error produces the same RFC 9457 `application/problem+json`
response a core endpoint produces, so clients cannot tell them apart.

---

## Frontend

Plugin frontend bundles are loaded by the SPA, which exposes a host runtime.

```tsx
import { useEffect, useState } from 'react';
import { definePlugin, getHost, type PluginPageProps } from '@cyberforge/plugin-sdk';

function MyPage({ host }: PluginPageProps) {
  const [message, setMessage] = useState('');

  useEffect(() => {
    host.api
      .get<{ message: string }>('/plugins/my-plugin/hello')
      .then((r) => setMessage(r.message))
      .catch((e) => host.toast.error(e.message));
  }, [host]);

  return <p>{message}</p>;
}

export default definePlugin({ slug: 'my-plugin', pages: { MyPage } });
```

The host object gives authenticated API access, the toast queue, navigation and
read-only identity — **without the plugin ever handling a token**. It inherits
refresh, CSRF and error shaping for free. It deliberately does not expose the
query client, router internals or the auth store, so a plugin cannot corrupt host
state.

```ts
interface CyberForgeHost {
  version: string;
  api: PluginApiClient;              // get/post/patch/put/delete
  toast: PluginToastApi;
  navigate: PluginNavigationApi;
  user: CurrentUser | null;
  can(permission: string): boolean;
  system: SystemInfo | null;
  theme: 'dark' | 'light';
}
```

### Themes

A theme overrides the semantic design tokens (ADR-0015) — which is why
retheming is a token change rather than a rewrite:

```json
{ "id": "forge-amber", "name": "Forge Amber", "mode": "dark",
  "tokens": { "--color-accent": "#f59e0b", "--color-accent-hover": "#d97706" } }
```

---

## Lifecycle

```
 discover ──► install ──► enable ──► (running) ──► disable ──► remove
   scan       register     import                    unload     unregister
   disk       in DB        code                                 (files kept)
```

```bash
# Discover what is on disk (including manifests that fail validation)
GET  /api/v1/plugins/discover

# Register — executes nothing
POST /api/v1/plugins            { "directory": "my-plugin" }

# Load the code
POST /api/v1/plugins/{id}/toggle { "enabled": true }

# What is live right now
GET  /api/v1/plugins/runtime
```

Or use the Plugins page, which drives the same endpoints.

**Disabling cannot unmount routes.** FastAPI provides no way to remove a route
from a running ASGI app, so a disabled plugin's endpoints remain reachable until
the backend restarts. The toggle response returns `restart_required: true` and
the UI says so, rather than implying the endpoints are gone.

**Removing never deletes files.** It unregisters the plugin and removes any lab
templates it contributed; the directory stays on disk so it can be reinstalled.
Deleting a user's files is not something a registry operation should do silently.

### Updating

Drop a newer version of the directory in place, then:

```bash
POST /api/v1/plugins/{id}/check-update   # re-reads the manifest from disk
POST /api/v1/plugins/{id}/update         # re-reads and reloads
```

No remote repository is contacted — that is the whole update-detection story in
v1, and the marketplace reports `remote_enabled: false` so nobody expects
otherwise.

---

## Testing a plugin

```bash
cd apps/backend
python -m app.cli plugins             # validates every manifest on disk
```

```python
# tests/test_my_plugin.py
import pytest
from app.plugins.loader import PluginLoader

def test_manifest_is_valid() -> None:
    loader = PluginLoader()
    entry = next(e for e in loader.discover() if e.directory == "my-plugin")
    assert entry.valid, entry.error

@pytest.mark.asyncio
async def test_plugin_endpoint(auth_client) -> None:
    response = await auth_client.get("/api/v1/plugins/my-plugin/hello")
    assert response.status_code == 200
```

---

## Reference

### Manifest fields

| Field | Required | Notes |
| ----- | -------- | ----- |
| `slug` | yes | Lowercase, hyphenated, 3–64 chars, unique |
| `name` | yes | Display name |
| `version` | no | Semver; defaults to `0.1.0` |
| `api_version` | no | Plugin API targeted; defaults to `1.0` |
| `capabilities` | no | Must match actual declarations |
| `backend_module` | no | Dotted path relative to the plugin directory |
| `routes` | no | `mount_path`, `router_attribute`, `tags` |
| `pages`, `widgets`, `themes` | no | Frontend contributions |
| `lab_templates` | no | Each `spec` is exactly a `POST /labs` body |
| `settings_schema`, `default_settings` | no | Rendered as a form in the UI |

### Plugin statuses

| Status | Meaning |
| ------ | ------- |
| `discovered` | Manifest found on disk, not registered |
| `installed` | Registered, not loaded |
| `active` | Loaded and running |
| `disabled` | Registered, deliberately not loaded |
| `error` | Load failed; see `load_error` |
| `incompatible` | Targets a different major plugin-API version |
