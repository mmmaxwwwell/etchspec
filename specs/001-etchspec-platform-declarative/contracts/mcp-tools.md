# Contract: MCP servers & tools

**Feature**: `001-etchspec-platform-declarative`
**Producers**: `apps/mcp-authoring` and `apps/mcp-machine`
(`@modelcontextprotocol/sdk`, stdio transport)
**Consumers**: any MCP client (agents)

This contract realises **Principle IV — MCP Parity** ("if a user can do it, an
agent can too"). There are **two MCP servers**:

1. **Authoring server** (`mcp-authoring`) — projects + render + preview. **No
   hardware.** Pure engine + filesystem.
2. **Machine-control server** (`mcp-machine`) — dry-run/frame/job/jog/status via
   the `Transport`. **Touches the 48W laser.** Runnable **standalone** so an
   agent can drive a locally-wired laser with no web UI (FR-042).

Both servers are **thin clients over the same engine + job-control core** as the
Fastify server. **Every tool maps 1:1 to a REST endpoint** in `api.md` (the
"Maps to" line on each tool). Input/output schemas are derived from the **same
Zod definitions** in `@etchspec/types` (`research.md` §13), so the MCP wire
shapes are identical to the REST wire shapes — field names match `api.md`
exactly.

**Safety invariant (machine server)**: the machine-control server enforces the
**same single job lock and the same safety rules** as the UI/REST path — it
shares the job-control core, not a parallel copy. Concurrent start from MCP + UI
→ exactly one job runs; the other tool call returns a `job_already_running`
error. Abort-on-`error:`/`ALARM:` (feed-hold + `M5`), single-client connect
(never `0x18`, use `$X`), and soft-limit clamping all apply identically (IC-001,
IC-004; FR-022/023/026; SC-005, SC-007).

### Error reporting
Tools return MCP tool errors carrying the same stable codes as `api.md`'s error
envelope: `validation_failed`, `not_found`, `conflict`,
`job_already_running` (a `conflict` specialization), `machine_busy`,
`transport_error`, `render_failed`. The structured error payload mirrors the
REST envelope (`error`, `message`, `details[]`).

---

## Server 1 — `mcp-authoring` (no hardware)

Tools operate on the projects dir and the pure engine. Safe for unattended/agent
use; cannot move the machine.

### `projects.list`
List all projects. **Maps to** `GET /v1/projects`.
- **Input**: `{}`
- **Output**: `{ "projects": [ { "id", "name", "schemaVersion", "operationCount", "updatedAt" } ] }`

### `projects.get`
Fetch a full manifest + asset list. **Maps to** `GET /v1/projects/:id`.
- **Input**: `{ "id": string }`
- **Output**: `{ "manifest": ProjectManifest, "assets": string[] }`
- **Errors**: `not_found`

### `projects.create`
Create a project on disk. **Maps to** `POST /v1/projects`.
- **Input**: `{ "id": string, "name": string, "manifest"?: ProjectManifest }`
- **Output**: `{ "project": ProjectSummary }`
- **Errors**: `conflict` (id exists), `validation_failed` (bad id/manifest)
- Note: agent-generated projects (e.g. emitted from an OpenSCAD repo) are created
  here; `id` is validated against path-traversal chars.

### `projects.validate`
Validate without rendering (schema + asset presence + bounds, FR-004).
**Maps to** `POST /v1/projects/:id/validate`.
- **Input**: `{ "id": string }`  — or `{ "manifest": ProjectManifest, "assets": string[] }` to validate an unsaved manifest.
- **Output**: `{ "valid": true }` **or** `{ "valid": false, "details": [ { "path", "message" } ] }`

### `projects.delete`
Delete a project folder. **Maps to** `DELETE /v1/projects/:id`.
- **Input**: `{ "id": string }`
- **Output**: `{ "deleted": true }`
- **Errors**: `not_found`, `conflict` (a job for it is running — the authoring
  server checks the shared job lock before deleting)

### `render`
Pure deterministic render. **Maps to** `POST /v1/projects/:id/render`.
- **Input**: `{ "id": string, "boundsMode"?: "error" | "clamp" }`
- **Output**:
```jsonc
{
  "gcode": string,
  "gcodeSha256": string,          // byte-identity proof (SC-001)
  "report": {
    "bbox": { "minX","minY","maxX","maxY" },
    "sizeMm": { "x","y" },
    "operationCount": number,
    "estimatedSeconds": number,
    "perOperation": [ { "index","type","estimatedSeconds" } ],
    "version": string,
    "warnings": string[]
  }
}
```
- **Errors**: `validation_failed`, `render_failed` (out-of-bounds in `error` mode), `not_found`

### `preview`
Annotated toolpath preview (FR-016). **Maps to** `GET /v1/projects/:id/preview.png`.
- **Input**: `{ "id": string, "width"?: number }`
- **Output**: `{ "image": { "mimeType": "image/png", "base64": string }, "report": Report }`
  (returned as an MCP image content block + a JSON block)
- **Errors**: `validation_failed`, `not_found`

### `status` (authoring health/ping, FR-055)
Liveness/version for the authoring server. **Maps to** `GET /health`.
- **Input**: `{}`
- **Output**: `{ "status": "ok", "version": string, "projectsDir": string }`

---

## Server 2 — `mcp-machine` (touches the laser; standalone-runnable)

Tools drive the `Transport`. The server can be spawned next to a locally-wired
laser with **no web UI** (FR-042) and uses the **shared job-control core** — the
same job lock, abort logic, and soft-limit clamp as the Fastify path.

### `machine.status`
One-shot GRBL status (`?`). **Maps to** `GET /v1/machine/status`.
- **Input**: `{}`
- **Output**:
```jsonc
{ "state": "Idle", "mpos": [number,number,number], "wco": [number,number,number],
  "feedSpeed": { "feed": number, "spindle": number }, "connected": boolean,
  "job": { "active": boolean, "jobId"?: string, "progress"?: number } }
```
- **Errors**: `transport_error`, `machine_busy`

### `machine.subscribe`
Stream live status + job events (FR-027). **Maps to** the WS `/v1/ws` stream.
- **Input**: `{ "topics"?: ["status","job"], "pollIntervalMs"?: number }`
- **Output**: a stream of notifications, each identical in shape to a WS frame in
  `api.md` §8.3 — `{ "type":"status", ... }` and `{ "type":"job", "event": ... }`.
  (Delivered as MCP progress/notification messages; the final result closes the
  subscription.)
- **Errors**: `transport_error`

### `job.dryRun`
Validate + bbox/time, **no motion** (FR-024). **Maps to** `POST /v1/projects/:id/dry-run`.
- **Input**: `{ "id": string, "boundsMode"?: "error" | "clamp" }`
- **Output**: `{ "bbox": {...}, "sizeMm": {...}, "estimatedSeconds": number, "linesTotal": number, "warnings": string[] }`
- **Errors**: `validation_failed`, `render_failed`, `not_found`

### `job.frame`
Trace the bbox at safe/low power (FR-024). Takes the job lock. **Maps to**
`POST /v1/projects/:id/frame`.
- **Input**: `{ "id": string, "power"?: number, "feed"?: number, "cycles"?: number }`
- **Output**: `{ "job": Job }` (`state: "framing"`)
- **Errors**: `job_already_running`, `machine_busy`, `transport_error`

### `job.start`
Start a burn via the character-counting stream (FR-021/025). **Explicit,
separable start step — nothing auto-fires (FR-033).** **Maps to**
`POST /v1/projects/:id/job`.
- **Input**: `{ "id": string, "boundsMode"?: "error" | "clamp", "expectGcodeSha256"?: string }`
- **Output**: `{ "job": Job }` (`state: "running"`)
- **Errors**: `job_already_running` (the shared lock), `machine_busy`,
  `validation_failed`, `render_failed`, `conflict` (hash mismatch), `transport_error`

### `job.pause`
Feed-hold (`!`). **Maps to** `POST /v1/jobs/:jobId/pause`.
- **Input**: `{ "jobId": string }`
- **Output**: `{ "job": Job }` (`state: "paused"`)
- **Errors**: `conflict` (no running job/wrong state), `not_found`

### `job.resume`
Cycle-start (`~`). **Maps to** `POST /v1/jobs/:jobId/resume`.
- **Input**: `{ "jobId": string }`
- **Output**: `{ "job": Job }` (`state: "running"`)
- **Errors**: `conflict`, `not_found`

### `job.stop`
Abort: feed-hold + `M5`, release connection (FR-022/025). Idempotent.
**Maps to** `POST /v1/jobs/:jobId/stop`.
- **Input**: `{ "jobId": string }`
- **Output**: `{ "job": Job }` (`state: "stopped"`)
- **Errors**: `not_found`

### `jog.move`
Bounded, soft-limit-clamped jog (FR-026). **Maps to** `POST /v1/machine/jog`.
- **Input**: `{ "mode": "relative" | "absolute", "x"?: number, "y"?: number, "z"?: number, "feed"?: number }`
- **Output**: `{ "accepted": true, "target": { "x", "y" }, "clamped": boolean, "warnings": string[] }`
- **Errors**: `conflict` (job running), `machine_busy`, `transport_error`

### `jog.home`
Homing (`$H`). **Maps to** `POST /v1/machine/home`.
- **Input**: `{}`
- **Output**: `{ "accepted": true }`
- **Errors**: `conflict`, `machine_busy`, `transport_error`

### `jog.unlock`
Clear alarm with **`$X`** (never `0x18` — IC-001). **Maps to** `POST /v1/machine/unlock`.
- **Input**: `{}`
- **Output**: `{ "accepted": true }`
- **Errors**: `transport_error`

### `jog.center`
Move to absolute bed center, clamped (FR-026). **Maps to** `POST /v1/machine/center`.
- **Input**: `{ "feed"?: number }`
- **Output**: `{ "accepted": true, "target": { "x", "y" } }`
- **Errors**: `conflict`, `machine_busy`, `transport_error`

### `machine.ping` (status/ping, FR-055)
Server liveness + transport reachability (cached). **Maps to** `GET /ready`.
- **Input**: `{}`
- **Output**: `{ "status": "ready" | "not_ready", "version": string, "transport": { "reachable": boolean, "checkedAt": string } }`

---

## Parity matrix (every UI/REST capability has an MCP tool)

| Capability | REST | Authoring tool | Machine tool |
|------------|------|----------------|--------------|
| List projects | `GET /v1/projects` | `projects.list` | — |
| Get project | `GET /v1/projects/:id` | `projects.get` | — |
| Create project | `POST /v1/projects` | `projects.create` | — |
| Validate project | `POST /v1/projects/:id/validate` | `projects.validate` | — |
| Delete project | `DELETE /v1/projects/:id` | `projects.delete` | — |
| Render (gcode+report) | `POST /v1/projects/:id/render` | `render` | — |
| Preview image | `GET /v1/projects/:id/preview.png` | `preview` | — |
| Machine status | `GET /v1/machine/status` | — | `machine.status` |
| Live status/progress | WS `/v1/ws` | — | `machine.subscribe` |
| Dry-run | `POST /v1/projects/:id/dry-run` | — | `job.dryRun` |
| Frame | `POST /v1/projects/:id/frame` | — | `job.frame` |
| Start job | `POST /v1/projects/:id/job` | — | `job.start` |
| Pause / Resume / Stop | `POST /v1/jobs/:jobId/{pause,resume,stop}` | — | `job.pause` / `job.resume` / `job.stop` |
| Jog | `POST /v1/machine/jog` | — | `jog.move` |
| Home / Unlock / Center | `POST /v1/machine/{home,unlock,center}` | — | `jog.home` / `jog.unlock` / `jog.center` |
| Health / Ready | `GET /health`, `/ready` | `status` | `machine.ping` |

> Asset **upload** (`POST /v1/projects/:id/assets`, untrusted multipart) is a
> browser-oriented transport concern. Agents author projects deterministically
> via `projects.create`/`projects.validate` (writing `project.json` + assets to
> the projects dir), so there is intentionally no MCP "upload" tool; parity is
> preserved at the capability level (create/validate a project with assets).
