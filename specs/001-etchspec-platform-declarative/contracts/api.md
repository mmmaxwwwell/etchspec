# Contract: HTTP REST + WebSocket API (Fastify server)

**Feature**: `001-etchspec-platform-declarative`
**Producer**: `apps/server` (Fastify)
**Consumers**: `apps/ui` (Preact), any LAN client; the MCP servers map 1:1 onto
these endpoints (see `mcp-tools.md`).

All routes are versioned under **`/v1`**. Bodies are `application/json` unless
noted (upload is `multipart/form-data`). All responses are JSON unless noted
(preview image is `image/png`). The server is single-user on a trusted LAN: **no
auth** (FR — auth `[DEFERRED]`), restrictive CORS by config, security headers via
helmet (FR-053).

This contract is the **wire format source of truth**. Field names below are
exact (camelCase). The shared TS types in `@etchspec/types` and the Zod schemas
(`research.md` §13) are the single definition; this document reflects them.

---

## 1. Conventions

### 1.1 Coordinates, units, naming
- All bed coordinates are **millimetres**, origin bottom-left, X right / Y up
  (matches GRBL work area; bed 400×392 reference). Field names: `x`, `y`, `z`.
- Power is `power` (0–100, percent). Speed is `speed` (mm/min). `passes` integer.
- Machine position from GRBL is `mpos: [x, y, z]` (array of 3 numbers, mm).

### 1.2 Correlation
Every request MAY include `X-Correlation-Id`; if absent the server generates
one. It is echoed in the response header and stamped on all Pino logs (FR-050).

### 1.3 Error envelope (typed hierarchy → HTTP, FR-051)
Every error response uses this shape:

```json
{
  "error": "validation_failed",
  "message": "human-readable summary",
  "details": [ { "path": "operations[2].asset", "message": "asset not found: logo.svg" } ],
  "correlationId": "01J..."
}
```

`error` is the stable machine code. `details` is present for validation errors
only. Mapping from the typed error hierarchy:

| Error class      | `error` code        | HTTP | When |
|------------------|---------------------|------|------|
| ValidationError  | `validation_failed` | 422  | schema/asset/placement invalid; bad upload MIME/size; zip-slip |
| NotFoundError    | `not_found`         | 404  | unknown projectId / job / asset |
| ConflictError    | `conflict`          | 409  | start while running; pause with no job; double-start; delete running project |
| MachineBusyError | `machine_busy`      | 409  | single-client bridge already in use by another client |
| TransportError   | `transport_error`   | 502  | connect/timeout/disconnect to laser; `M5` attempted |
| RenderError      | `render_failed`     | 422  | out-of-bounds geometry (default mode), unsupported asset content |
| AppError (base)  | `internal_error`    | 500  | unhandled; boundary catch-all |

`409` is used for both `conflict` and `machine_busy`; clients disambiguate on the
`error` code. `502` is used for transport faults (the laser is an upstream).

---

## 2. Health & readiness (FR-055)

### GET `/health`
Liveness. No dependencies touched.
- **200** `{ "status": "ok", "version": "1.4.0" }`

### GET `/ready`
Readiness, incl. a **cached** transport-reachability probe.
- **200** `{ "status": "ready", "transport": { "reachable": true, "checkedAt": "<iso>" } }`
- **503** `{ "status": "not_ready", "transport": { "reachable": false, ... } }`

---

## 3. Projects

A project is a folder under the projects dir: `project.json` + `assets/`
(PNG/JPG/SVG). The wire `Project` summary and full `ProjectManifest` mirror the
on-disk `project.json` (schema-versioned).

### Wire shapes

```jsonc
// Project summary (list item)
{
  "id": "coaster",                 // = folder name, [a-z0-9-_], unique
  "name": "Slate Coaster",
  "schemaVersion": 1,
  "operationCount": 3,
  "updatedAt": "2026-06-01T12:00:00Z"
}

// ProjectManifest (full project.json)
{
  "schemaVersion": 1,
  "name": "Slate Coaster",
  "machine": { "bedX": 400, "bedY": 392, "bedZ": 40, "spindleMax": 1000, "units": "mm" },  // flat fields per project.schema.json (authoritative)
  "operations": [
    {
      "type": "engrave-raster",          // engrave-raster | cut | trace | engrave-vector-fill
      "asset": "logo.png",               // ref into assets/
      "settings": { "power": 60, "speed": 1200, "passes": 1, "lineInterval": 0.1, "dither": "atkinson" },
      "placement": { "x": 50, "y": 50, "scale": 1.0, "rotation": 0, "anchor": "bottom-left" }
    }
  ]
}
```
`operations[]` order **is** execution order (FR-003). `settings` carries type-
specific extras (`lineInterval`/`dither` for raster; `fillAngle`/`fillSpacing`
for vector-fill; etc.) validated per `type`.

### GET `/v1/projects`
List all projects.
- **200** `{ "projects": [ <Project summary>, ... ] }`

### POST `/v1/projects`
Create a new (empty or manifest-seeded) project on disk.
- **Request** `{ "id": "coaster", "name": "Slate Coaster", "manifest"?: <ProjectManifest> }`
- **201** `{ "project": <Project summary> }`
- **409** `conflict` — id already exists
- **422** `validation_failed` — bad id (path chars / traversal) or invalid manifest

### GET `/v1/projects/:id`
Fetch the full manifest.
- **200** `{ "manifest": <ProjectManifest>, "assets": ["logo.png","cut.svg"] }`
- **404** `not_found`

### PUT `/v1/projects/:id`
Replace the manifest (FR-032: settings/placement editable & saved back). Assets
are managed via upload, not here.
- **Request** `{ "manifest": <ProjectManifest> }`
- **200** `{ "project": <Project summary> }`
- **422** `validation_failed` (field-level `details`); **404** `not_found`

### DELETE `/v1/projects/:id`
Delete the project folder.
- **204** (no body)
- **404** `not_found`
- **409** `conflict` — a job for this project is currently running

### POST `/v1/projects/:id/assets` — upload (multipart, **untrusted**, FR-005)
Upload one project bundle (a `.zip`) **or** individual asset files into an
existing project. `multipart/form-data`.
- **Request**: parts — `file` (the bundle/asset), optional `kind=bundle|asset`.
- Server MUST: validate MIME (`image/png`,`image/jpeg`,`image/svg+xml`,
  `application/zip` only); enforce max bundle size and max per-asset size
  (config); reject any zip entry whose normalized path escapes the project dir
  (zip-slip/traversal); never execute or expand SVG scripts/entities; never
  partially import (validate fully, then commit).
- **201** `{ "project": <Project summary>, "added": ["logo.png"] }`
- **422** `validation_failed` — bad MIME / oversize / traversal / bad schema, with
  `details` naming the offending entry. Example:
  `{"error":"validation_failed","details":[{"path":"assets/../../etc/x","message":"path escapes project dir"}]}`

---

## 4. Render / preview / validate (engine, no hardware)

### POST `/v1/projects/:id/render`
Run the pure engine `render(project)` (FR-010). Returns gcode + report; preview
fetched separately (or inline by flag).
- **Request** (optional) `{ "boundsMode": "error" | "clamp" }` (default `error`, FR-013)
- **200**
```jsonc
{
  "gcode": "G21 G90 M5 S0\n...",        // the full program (text)
  "gcodeSha256": "abc123...",           // byte-identity proof (SC-001)
  "report": {
    "bbox": { "minX": 50, "minY": 50, "maxX": 130, "maxY": 122 },
    "sizeMm": { "x": 80, "y": 72 },
    "operationCount": 3,
    "estimatedSeconds": 742.5,
    "perOperation": [ { "index": 0, "type": "engrave-raster", "estimatedSeconds": 600.0 } ],
    "version": "1.4.0",                  // etchspec engine version baked into gcode header
    "warnings": []                       // e.g. clamp warnings, empty-program note
  }
}
```
- **422** `validation_failed` (invalid manifest/asset) or `render_failed`
  (out-of-bounds in `error` mode) — message names the operation index.
- **404** `not_found`

### POST `/v1/projects/:id/validate`
Validate without rendering (schema + asset presence + placement bounds, FR-004).
- **200** `{ "valid": true }`
- **422** `validation_failed` with field-level `details` (does not throw 200/422
  ambiguity — invalid is always 422).

### GET `/v1/projects/:id/preview.png`
The annotated toolpath preview image (FR-016): engrave shaded by power, cut vs
trace distinct, travels dashed, bbox/size/time annotated.
- Query: `?w=<px>` optional. Server renders from the current manifest.
- **200** `image/png` (binary)
- **422** `validation_failed`; **404** `not_found`

> The interactive preview in the UI is built client-side from the same render
> output (segments) — the PNG is the deterministic-equivalent server render.

---

## 5. Machine status (read-only, FR-027)

### GET `/v1/machine/status`
One-shot GRBL status (server sends `?`, parses `<...>`).
- **200**
```jsonc
{
  "state": "Idle",                    // Idle|Run|Hold|Alarm|Jog|Home|Door|Check|Unknown
  "mpos": [0.0, 0.0, 40.964],
  "wco": [0.0, 0.0, 0.0],
  "feedSpeed": { "feed": 0, "spindle": 0 },
  "connected": true,
  "job": { "active": false }          // or { active:true, jobId, progress, ... } (see §6)
}
```
- **502** `transport_error` — not reachable; **409** `machine_busy` — single-
  client bridge held elsewhere.

---

## 6. Jobs (safety-critical, FR-024/025/022)

A **single job lock** is enforced server-side (FR-025, SC-005). The same lock is
honored by the machine-control MCP server (`mcp-tools.md`) — UI + MCP cannot both
hold a job. Concurrent start → one runs, the other gets **409 `conflict`**
(`"job already running"`).

### Wire shapes

```jsonc
// Job
{
  "jobId": "01J...",
  "projectId": "coaster",
  "state": "running",                  // queued|framing|running|paused|completed|failed|stopped
  "progress": 0.42,                    // 0..1 (acked lines / total)
  "linesTotal": 5821,
  "linesAcked": 2445,
  "startedAt": "2026-06-01T12:00:00Z",
  "endedAt": null,
  "result": null,                      // completed|failed|stopped
  "grblError": null,                   // e.g. "error:9" on abort (FR-022)
  "settingsSnapshot": { ... }          // manifest snapshot persisted to SQLite (FR-028)
}
```

### POST `/v1/projects/:id/dry-run`
Validate + compute bbox/time, **no motion** (FR-024). Does not take the job lock
(no hardware touched) but does require transport-free render.
- **200** `{ "bbox": {...}, "sizeMm": {...}, "estimatedSeconds": 742.5, "linesTotal": 5821, "warnings": [] }`
- **422** `validation_failed` / `render_failed`

### POST `/v1/projects/:id/frame`
Trace the job's bounding box at safe/low power (FR-024). Takes the job lock for
its duration; emits a small framing program.
- **Request** (optional) `{ "power": 1, "feed": 3000, "cycles": 1 }`
- **202** `{ "job": <Job state=framing> }` (progress streamed over WS)
- **409** `conflict` (job already running) / `machine_busy`; **502** `transport_error`

### POST `/v1/projects/:id/job` — start a burn (FR-025)
Renders (or accepts a prior render hash for consistency) and streams via the
character-counting protocol (FR-021). **Nothing auto-fires elsewhere; this
endpoint is the explicit, separable start step (FR-033).**
- **Request** (optional) `{ "boundsMode": "error", "expectGcodeSha256"?: "abc..." }`
  — if `expectGcodeSha256` is given and the fresh render's hash differs, the
  server rejects with **409 `conflict`** (project changed since preview).
- **202** `{ "job": <Job state=running> }`
- **409** `conflict` — job already running (job lock) / hash mismatch
- **409** `machine_busy` — bridge held by another client
- **422** `validation_failed` / `render_failed`
- **502** `transport_error`

### POST `/v1/jobs/:jobId/pause`
Feed-hold (`!`).
- **200** `{ "job": <Job state=paused> }`
- **409** `conflict` — no running job / wrong state; **404** `not_found`

### POST `/v1/jobs/:jobId/resume`
Cycle-start (`~`).
- **200** `{ "job": <Job state=running> }`
- **409** `conflict`; **404** `not_found`

### POST `/v1/jobs/:jobId/stop`
Abort: feed-hold + `M5`, mark stopped, release the connection (FR-022/025).
Idempotent: stopping an already-stopped/finished job returns its terminal state.
- **200** `{ "job": <Job state=stopped> }`
- **404** `not_found`

### GET `/v1/jobs/:jobId`
Fetch a job (running or historical from SQLite).
- **200** `{ "job": <Job> }`; **404** `not_found`

### GET `/v1/jobs`
List recent job history (FR-028).
- Query: `?projectId=&limit=&offset=`
- **200** `{ "jobs": [ <Job>, ... ], "total": 137 }`

---

## 7. Jog / home / center (FR-026)

All jog targets are **soft-limit clamped** to the configured bed; out-of-range
requests are clamped and a `warning` is returned (never an out-of-bounds move).
These take the job lock briefly and fail with **409** if a job is running.

### POST `/v1/machine/jog`
Relative or absolute bounded jog.
- **Request** `{ "mode": "relative" | "absolute", "x"?: 5, "y"?: 0, "z"?: 0, "feed"?: 1500 }`
- **200** `{ "accepted": true, "target": { "x": 105, "y": 50 }, "clamped": false, "warnings": [] }`
- **409** `conflict` (job running) / `machine_busy`; **502** `transport_error`

### POST `/v1/machine/home`
GRBL homing (`$H`).
- **200** `{ "accepted": true }`
- **409** / **502** as above

### POST `/v1/machine/unlock`
Clear alarm with **`$X`** (never `0x18` — see IC-001 / `laser_common.py` note).
- **200** `{ "accepted": true }`
- **502** `transport_error`

### POST `/v1/machine/center`
Move to the absolute bed center (`bedX/2, bedY/2`), clamped (FR-026).
- **Request** (optional) `{ "feed": 3000 }`
- **200** `{ "accepted": true, "target": { "x": 200, "y": 196 } }`
- **409** / **502** as above

---

## 8. WebSocket protocol — `/v1/ws` (FR-027)

A single WebSocket endpoint carries machine status + job events. Native browser
`WebSocket`; all frames are JSON objects with a `type` discriminator. The MCP
`machine.subscribe` tool (see `mcp-tools.md`) is a thin wrapper over this stream.

### 8.1 Connect
Client connects to `ws(s)://<host>/v1/ws`. Server immediately sends a `hello`
then begins status frames. No auth (trusted LAN).

```jsonc
// server → client, on connect
{ "type": "hello", "version": "1.4.0", "pollIntervalMs": 250, "correlationId": "01J..." }
```

### 8.2 Client → server messages
```jsonc
{ "type": "subscribe", "topics": ["status", "job"] }   // default: both
{ "type": "ping" }
```
Control actions are **not** issued over WS — they go through the REST endpoints
(§6/§7) so the typed-error mapping and job lock apply uniformly. WS is read-only.

### 8.3 Server → client frames

**Status frame** (emitted every `pollIntervalMs`, from GRBL `?`):
```jsonc
{
  "type": "status",
  "state": "Run",                      // Idle|Run|Hold|Alarm|Jog|Home|Door|Check|Unknown
  "mpos": [120.5, 88.0, 40.0],
  "wco": [0, 0, 0],
  "feedSpeed": { "feed": 1200, "spindle": 600 },
  "connected": true,
  "progress": 0.42,                    // present iff a job is active; 0..1
  "ts": "2026-06-01T12:01:00.250Z"
}
```

**Job event frames** (state transitions, FR-022/025):
```jsonc
{ "type": "job", "event": "started",   "jobId": "01J...", "projectId": "coaster", "linesTotal": 5821 }
{ "type": "job", "event": "progress",  "jobId": "01J...", "progress": 0.42, "linesAcked": 2445 }
{ "type": "job", "event": "paused",    "jobId": "01J..." }
{ "type": "job", "event": "resumed",   "jobId": "01J..." }
{ "type": "job", "event": "completed", "jobId": "01J...", "result": "completed" }
{ "type": "job", "event": "stopped",   "jobId": "01J...", "result": "stopped" }
{ "type": "job", "event": "failed",    "jobId": "01J...", "result": "failed", "grblError": "error:9", "message": "ALARM:1 during stream at line 2446" }
```

**Error / transport frames**:
```jsonc
{ "type": "transport", "connected": false, "message": "socket closed" }
{ "type": "pong" }
```

### 8.4 Reconnect & restart reconciliation
On server restart with a job that was "running", the server does **not** assume
ownership: on boot it queries machine status and reconciles (spec edge case);
the next `status` frame reflects the real machine `state`, and any orphaned job
row is closed as `failed`/`stopped` in SQLite. Clients reconnect with a fresh
`hello`.

---

## 9. Cross-cutting

- **CORS** (FR-053): restrictive, configured origins (default localhost + LAN
  host). Non-allowed origin → request rejected by the CORS plugin.
- **Security headers** (FR-053): helmet defaults (CSP, X-Content-Type-Options,
  etc.) on all responses incl. the static UI.
- **Graceful shutdown** (FR-054): on SIGTERM the server stops accepting new
  requests, aborts any in-flight job (feed-hold + `M5`), releases the transport,
  closes WS connections, flushes Pino, within the configured timeout (default
  30s).
