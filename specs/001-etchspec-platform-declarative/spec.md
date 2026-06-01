# Feature Specification: etchspec platform

**Feature Branch**: `001-etchspec-platform-declarative`
**Created**: 2026-06-01
**Status**: Draft
**Input**: "Declarative, code-first laser projects → deterministic render engine →
authoring/preview web UI + MCP servers, for a GRBL engraver (Atomstack A40 Pro V2)."

## Summary

etchspec turns a **declarative project** (a folder: raster + SVG assets, an ordered
list of operations with per-operation power/speed settings, and bed placement) into a
**deterministic laser job** (G-code) plus a **preview**. A lightweight web UI lets a
single user manage projects, preview the toolpath, jog/align the machine, and run +
monitor jobs. A matching **MCP surface** exposes every one of those capabilities to
agents. The render engine is a pure function: same project + same version → identical
G-code.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Render a project to a previewable, deterministic job (Priority: P1)

A user has a project folder (assets + `project.json`). They render it and get G-code
plus a toolpath preview (engrave shaded by power, cuts/traces distinct, travels dashed,
bbox + size + time estimate). Re-rendering the same project yields byte-identical
G-code.

**Why this priority**: The engine is the heart of etchspec; everything else is a client
of it. Determinism + preview is the irreducible MVP — without it there is no product.

**Independent Test**: Run the engine on a sample project (no hardware) and assert the
G-code matches a committed golden file and a preview PNG is produced.

---

### User Story 2 — Run a job on the laser, safely, with live status (Priority: P1)

A user selects a rendered project, optionally **dry-runs** (validate + bbox/time, no
motion) and **frames** (trace the bbox at safe power), then **starts** the job. They see
live state and progress; they can **pause/resume** and **stop** (feed-hold + `M5`). A
GRBL `error:`/`ALARM:` aborts the job safely.

**Why this priority**: Sending jobs to the machine is the core action. Safety + live
feedback are mandatory for a 48W laser.

**Independent Test**: Stream a job through a **loopback/fake Transport** that emulates
GRBL `ok`/`error` and assert the character-counting protocol, abort-on-error, and
progress events behave correctly — no real hardware.

---

### User Story 3 — Manage projects + jog/align via the web UI (Priority: P2)

A user opens the web UI, sees their projects, uploads a new project bundle (validated),
opens one to view its preview, and uses jog / home / **go-to-center** to align a fixture
before running.

**Why this priority**: Makes the platform usable day-to-day. Depends on the engine (US1)
and job control (US2) but adds the human surface (project manager + jogger + preview).

**Independent Test**: Drive the web server's REST+WS API (Playwright / mcp-browser)
against a fake Transport: upload a bundle, list it, fetch its preview, issue jog
commands, observe status over WebSocket.

---

### User Story 4 — Do everything an agent can do via MCP (Priority: P2)

An agent connects to the etchspec MCP servers and performs the same operations: list/
create/validate/render projects (authoring server) and frame/dry-run/start/stop/jog/
status (machine server). The machine server can run standalone so an agent drives a
locally-connected laser with no web UI.

**Why this priority**: MCP parity is a constitutional principle. It also unlocks
agent-generated projects (e.g. from OpenSCAD repos) and automated runs.

**Independent Test**: Spawn each MCP server and call its tools over the real MCP
protocol against a fake Transport; assert tool results match the equivalent REST calls.

---

## Edge Cases & Failure Modes

- **Invalid project bundle** (missing manifest, bad schema, asset referenced but
  absent, unsupported asset type, path traversal/zip-slip in upload) → reject with a
  precise validation error; never partially import; never execute uploaded content.
- **Operation references missing/oversized asset** → validation error naming the
  operation index and asset.
- **Job exceeds bed bounds** → render-time error (or clamp + warn, per FR-013); never
  silently emit out-of-bounds moves.
- **GRBL `error:`/`ALARM:` mid-stream** → feed-hold + `M5`, mark job failed, surface the
  GRBL code; connection released.
- **Transport disconnect / timeout mid-job** → abort, mark failed, attempt `M5`, release
  socket; status reflects "disconnected".
- **Second client already holds the bridge** (single-client) → connect fails with a
  clear "machine busy / in use" error, not a hang.
- **Pause then stop**, **stop with no running job**, **start while a job is running** →
  defined, idempotent responses (no double-start).
- **Concurrent job start** (UI + MCP at once) → a single job lock; the second request is
  rejected with "job already running".
- **Empty operation list / zero-motion program** → render succeeds, preview shows
  nothing, dry-run reports 0 time; sending is a no-op with a warning.
- **Web/MCP server restart with a job "running"** → on boot, reconcile: query machine
  status; never assume a job is still owned across restart.

## Requirements *(mandatory)*

### Project format & validation
- **FR-001**: A project MUST be a folder containing `project.json` (schema-versioned)
  and an `assets/` directory of raster (PNG/JPG) and/or vector (SVG) files.
- **FR-002**: `project.json` MUST declare `schemaVersion`, a machine/bed reference
  (bed size + spindle max + units), and an ordered `operations[]`.
- **FR-003**: Each operation MUST specify `asset` (ref into assets/), `type`
  (`engrave-raster` | `cut` | `trace` | `engrave-vector-fill`), `settings`
  (`power` %, `speed` mm/min, `passes`, type-specific extras), and `placement`
  (position/scale/rotation on the bed). Array order = execution order.
- **FR-004**: The system MUST validate a project against a published JSON Schema and
  reject invalid projects with a precise, field-level error.
  Example: operation[2].asset="logo.svg" not in assets/ → 422
  `{"error":"validation_failed","details":[{"path":"operations[2].asset","message":"asset not found: logo.svg"}]}`
- **FR-005**: Upload MUST treat bundles as untrusted: reject unsupported asset MIME
  types, enforce a max bundle/asset size, and reject any entry whose path escapes the
  project dir (zip-slip / traversal). Uploaded content MUST never be executed.

### Render engine (deterministic)
- **FR-010**: The engine MUST expose a pure function
  `render(project) → { gcode, preview, report }` with no I/O, clocks, randomness, or
  network access in the render path.
- **FR-011**: Given the same project bytes and the same etchspec version, `render` MUST
  produce **byte-identical** G-code.
  Example: rendering `samples/coaster` twice → identical SHA-256 of the gcode.
- **FR-012**: The engine MUST implement all four operation types:
  engrave-raster (boustrophedon scan, S per pixel darkness × power, laser off on
  travels), cut (vector path follow at power/speed, configurable passes), trace/score
  (vector path follow at low power), engrave-vector-fill (hatch/offset fill of closed
  vector shapes).
- **FR-013**: The engine MUST keep all emitted coordinates within the configured bed
  (soft-limit). Out-of-bounds geometry MUST error at render time (default) with a clear
  message; an explicit `clamp` mode MAY clamp + warn.
- **FR-014**: `report` MUST include bbox, overall size (mm), per-operation + total
  estimated run time, and operation count.
- **FR-015**: The engine MUST emit a safe G-code preamble (`G21 G90 M5 S0`) and a
  trailing park + `M5`.
- **FR-016**: `preview` MUST render the toolpath (engrave shaded by power, cut vs trace
  distinct, travels dashed, bbox + size + time annotated) as an image; an interactive
  view is provided by the web UI.

### Transport & job control (safety)
- **FR-020**: The laser MUST be reached via a `Transport` interface with at least a TCP
  implementation (`host:port`, WiFi bridge) and a USB-serial implementation (GRBL tty),
  selectable by config. A fake/loopback Transport MUST exist for tests.
- **FR-021**: Streaming MUST use the GRBL **character-counting** protocol (bounded by
  GRBL's RX buffer; refill on each `ok`).
- **FR-022**: On any `error:` or `ALARM:` during a job, the system MUST feed-hold + send
  `M5`, mark the job failed, surface the GRBL code, and release the connection.
- **FR-023**: The control connection MUST be single-client: opened for an operation and
  released when idle; a busy machine MUST yield a clear error, not a hang. (The bridge
  must never receive `0x18` on connect; use `$X` to clear alarms.)
- **FR-024**: The system MUST support **dry-run** (validate + bbox/time, no motion) and
  **frame** (trace the job bbox at a safe/low power) before a burn.
- **FR-025**: The system MUST support **start, pause (feed-hold), resume (cycle-start),
  stop (feed-hold + `M5`)**, and a single **job lock** preventing concurrent jobs.
- **FR-026**: The system MUST support **jog** (bounded + soft-limit clamped), **home**
  (`$H`), **unlock** (`$X`), and **go-to-absolute-center**.
- **FR-027**: The system MUST poll GRBL status (`?`) and publish state + progress over a
  **WebSocket** to the UI, and expose equivalent get-status + subscribe via MCP.
- **FR-028**: Job run history (project, settings snapshot, start/end, result, GRBL
  errors) MUST be persisted in **SQLite**; projects persist as **folders** on disk.

### Web UI (Preact)
- **FR-030**: A `UI_FLOW.md` MUST document every screen/flow; E2E tests MUST cover each.
- **FR-031**: The UI MUST provide: project list/manager (upload/select/delete), project
  preview (interactive toolpath + report), a jogger (jog/home/center) with live status,
  and a run panel (dry-run/frame/start/pause/resume/stop + progress).
- **FR-032**: The UI MUST NOT be an art/vector editor in v1 (assets authored
  externally). Per-operation **settings** (power/speed/passes) and **placement** MAY be
  edited and saved back into `project.json`.
- **FR-033**: Destructive/hardware actions (start, stop, delete) MUST require explicit
  user action; nothing auto-fires the laser.

### MCP surface (parity)
- **FR-040**: Two MCP servers MUST exist: **authoring** (project CRUD + validate +
  render + preview, no hardware) and **machine-control** (dry-run/frame/start/pause/
  resume/stop/jog/home/center/status, via Transport).
- **FR-041**: Every web-UI capability MUST have an equivalent MCP tool; the UI and MCP
  servers MUST both be thin clients over the same engine + job-control core.
- **FR-042**: The machine-control server MUST be runnable standalone (no web UI), so an
  agent can drive a locally-connected laser; it MUST honor the same job lock + safety
  rules as the UI path.

### Cross-cutting (public preset)
- **FR-050**: Structured JSON logging (Pino) with levels + correlation IDs across server
  + MCP; configurable destination.
- **FR-051**: A typed error hierarchy (ValidationError, NotFoundError, ConflictError,
  MachineBusyError, TransportError, …) with codes + HTTP mappings; unhandled exceptions
  caught at boundaries.
- **FR-052**: Config via three-layer precedence (defaults → config file → env), fail-
  fast validated; machine profile (bed/port/transport) is config. Secrets via env only.
- **FR-053**: Security headers on the web server; restrictive CORS (configured origins);
  upload validation per FR-005; Tier-1 security scanning in CI (deps + secrets + SAST).
- **FR-054**: Graceful shutdown (default 30s): finish/abort in-flight job safely
  (feed-hold + `M5`), release transport, close WS, flush logs.
- **FR-055**: Health: `/health` (liveness) + `/ready` (readiness incl. transport
  reachability check, cached); MCP servers expose a status/ping tool.
- **FR-056**: Idempotent setup: first-run creates projects dir + SQLite schema
  (migrations); re-runs are no-ops.

## Success Criteria

- **SC-001**: Engine golden tests pass — sample projects render to committed G-code;
  re-render is byte-identical. [validates FR-010, FR-011, FR-012, FR-015]
- **SC-002**: Invalid bundles (schema, missing asset, traversal, bad MIME, oversize) are
  all rejected with precise errors; no partial import. [validates FR-004, FR-005]
- **SC-003**: Job streaming over the fake Transport uses character-counting, aborts on
  `error:`/`ALARM:` with feed-hold + `M5`, and emits correct progress. [validates
  FR-021, FR-022, FR-027]
- **SC-004**: Out-of-bounds geometry errors at render; jog/center stay within bed.
  [validates FR-013, FR-026]
- **SC-005**: Single job lock — concurrent start (UI + MCP) yields one running job, one
  rejection. [validates FR-023, FR-025, FR-042]
- **SC-006**: Every UI_FLOW.md flow has a passing E2E test (mcp-browser). [validates
  FR-030, FR-031]
- **SC-007**: For each web capability, the equivalent MCP tool returns matching results
  against the same fake Transport. [validates FR-040, FR-041, FR-042]
- **SC-008**: Zero critical vulnerabilities + no secrets in CI security scan. [validates
  FR-053]
- **SC-009**: Graceful shutdown aborts an in-flight job (feed-hold + `M5`) and releases
  the transport within the timeout. [validates FR-054]

## Testing *(mandatory)*

- **Unit**: schema validation, gcode emitters per op type, char-counting buffer math,
  status parser, soft-limit clamp, bbox/time estimate.
- **Golden/determinism**: sample projects → exact gcode; re-render byte-identical
  (hash). Aggregated by `scripts/test-golden.sh`.
- **Integration (real engine + fake Transport + real MCP protocol)**: full job lifecycle
  (dry-run → frame → start → pause → resume → stop), abort-on-error, job lock, history
  persisted to SQLite. MCP servers exercised over stdio with their real tool calls.
- **E2E (mcp-browser, headless Chromium on Linux)**: every UI_FLOW.md flow — upload,
  list, preview, jog/center, run + live progress over WS — against a fake Transport.
- **Security**: CI Tier-1 (npm audit / osv, gitleaks, semgrep/eslint-security).

## Non-Goals (with rationale)

- **Canvas/vector art editor** — authoring is done in Inkscape/OpenSCAD; etchspec
  arranges, tunes, previews, and runs. Building an editor would dwarf the core value.
- **Camera calibration/alignment** — planned future; v1 designs the transport + UI so it
  can slot in, but ships go-to-center + fixtures for deterministic placement instead.
- **Multi-user auth / accounts / cloud sync** — single-user on a trusted LAN; auth is
  out of scope (documented security boundary).
- **Non-GRBL controllers (Ruida, etc.) and DXF/AI/PDF import** — v1 is GRBL + SVG/raster
  only; keeps the engine contract small and deterministic.
- **Deployment/host concerns** — etchspec is just an app; where it runs (Pi, desktop) is
  not a design input.

## Enterprise Infrastructure Decisions (public preset)

- **Logging**: Pino, structured JSON, 5 levels, correlation IDs; destination via config.
- **Errors**: typed hierarchy (AppError → Validation/NotFound/Conflict/MachineBusy/
  Transport/Render), codes + HTTP mappings; boundary catch-all.
- **Config**: defaults → config file (TOML) → env; fail-fast validation; machine profile
  is config; secrets via env only.
- **Auth**: none (single-user, trusted LAN) — `[DEFERRED]` with explicit boundary; if
  ever exposed beyond LAN, add a token gate before the machine-control routes.
- **CORS**: restrictive, configured origins (default localhost + LAN host).
- **Security scanning**: Tier-1 (dep audit + gitleaks + SAST) in CI.
- **Rate limiting**: `[DEFERRED]` — single-user; recommend a basic per-IP limit on
  upload + machine routes if exposed.
- **Observability (metrics/tracing)**: `[DEFERRED]` — logs + correlation IDs only at
  this scale.
- **Migration/seed**: SQLite migrations for job-history schema; seed = a couple of
  sample projects + a fake-machine profile for tests/dev.
- **Branching**: feature branches with PRs; squash-merge.
- **CI/CD**: GitHub Actions — lint, typecheck, unit, golden/determinism, integration,
  E2E, security; agents read logs via `gh` and auto-push fixes until green.
- **Shutdown**: graceful, 30s, job-safe (feed-hold + `M5`), release transport.
- **Health**: `/health` + `/ready` (cached transport-reachability); MCP status tool.
- **DX**: pnpm scripts (dev, build, test, test:golden, test:e2e, lint, typecheck);
  one-command dev (`pnpm dev` runs server + UI); fake-machine profile for hardware-free
  dev; flake.nix devShell; VS Code debug configs.
