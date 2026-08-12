# Hello CyberForge — reference plugin

The canonical example of every CyberForge extension point. Copy this directory
as the starting point for a real plugin.

## Layout

```
plugins/hello-cyberforge/
├── cyberforge.plugin.json   # manifest — the plugin contract
├── backend.py               # APIRouter + register(context)
└── README.md
```

## Installing it

1. **Discover** — `GET /api/v1/plugins/discover` lists every directory under
   `CYBERFORGE_PLUGINS_DIR`, with a validation error for any malformed manifest.
2. **Install** — `POST /api/v1/plugins` with `{"directory": "hello-cyberforge"}`.
   This only *registers* the plugin; it does not execute any of its code.
3. **Enable** — `POST /api/v1/plugins/{id}/toggle` with `{"enabled": true}`.
   The backend module is imported and `register(context)` is called.

Or from the Plugins page in the UI, which drives the same endpoints.

## What it contributes

| Capability       | What you get                                                     |
| ---------------- | ---------------------------------------------------------------- |
| `backend_module` | `backend.py` imported and `register(ctx)` invoked                |
| `routes`         | Four endpoints under `/api/v1/plugins/hello-cyberforge`          |
| `widget`         | A dashboard widget entry (`HelloStatsWidget`)                    |
| `frontend_page`  | A nav entry and route (`HelloPage`)                              |
| `theme`          | "Forge Amber" — overrides the accent design tokens               |
| `lab_template`   | "Hello Plugin Lab" — appears alongside the built-in templates    |

## Endpoints

| Method | Path                                        | Permission    |
| ------ | ------------------------------------------- | ------------- |
| GET    | `/api/v1/plugins/hello-cyberforge/hello`    | authenticated |
| GET    | `/api/v1/plugins/hello-cyberforge/stats`    | `lab:read`    |
| GET    | `/api/v1/plugins/hello-cyberforge/settings` | `plugin:read` |
| GET    | `/api/v1/plugins/hello-cyberforge/echo/{v}` | authenticated |

Plugin routes are always mounted beneath `/api/v1/plugins/{slug}`, so a plugin
cannot shadow a core route.

## Security note — read this

**Plugins are trusted code.** A loaded plugin runs inside the backend process
with its full privileges: database access, filesystem access, network access.
There is no sandbox, and CyberForge does not claim one.

What *is* enforced:

- **Path confinement** — a plugin directory is resolved and must remain inside
  `CYBERFORGE_PLUGINS_DIR`; `..` and symlink escapes are rejected.
- **Opt-in loading** — installing never executes code; only enabling does.
- **Route namespacing** — plugin routes cannot shadow core routes.
- **Manifest validation** — a manifest whose declared capabilities are not
  backed by real declarations is refused before any code is imported.
- **API versioning** — a plugin targeting a different major plugin-API version
  is marked `incompatible` rather than loaded.

Treat installing a plugin with the same care as installing a Python package into
your backend, because that is what it is.

## Disabling

Disabling drops the loader's handle and marks the plugin inactive, but **routes
already mounted on a running ASGI app cannot be removed**. The toggle response
returns `restart_required: true` when that applies. Restart the backend to fully
unmount them.
