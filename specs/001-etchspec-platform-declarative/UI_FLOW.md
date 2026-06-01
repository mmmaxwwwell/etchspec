# UI Flow: etchspec Web UI (Preact + Vite)

**Feature**: `001-etchspec-platform-declarative`
**Consumers**: `apps/ui` (Preact) over the Fastify REST + WebSocket API
**Source of truth**: `spec.md` (FR-030..FR-033, User Story 3), `contracts/api.md`
(wire field names), `interview-notes.md`.

This document is **normative for the UI** (FR-030). Every screen and every flow
described here MUST have a corresponding **mcp-browser E2E test** running against a
**fake Transport** (FR-030 / SC-006 — see [§9](#9-e2e-coverage-mandate)). Field names
below are exact and match `contracts/api.md` (camelCase, millimetres, power 0–100 %,
speed mm/min).

## Scope (v1)

The web UI is a **project manager + preview + jogger + run panel** — a thin client over
the same engine + job-control core as the MCP servers (FR-041). It is explicitly **NOT
an art/vector editor** (FR-032); assets are authored externally (Inkscape / OpenSCAD).
The UI MAY edit per-operation **settings** (`power`/`speed`/`passes` + type-specific
extras) and **placement**, and save them back into `project.json` via `PUT /v1/projects/:id`.

**Destructive / hardware actions (start, stop, delete) require explicit confirmation;
nothing auto-fires the laser** (FR-033). Live status arrives over the WebSocket `/v1/ws`
(FR-027); the UI never issues control actions over WS (WS is read-only).

Camera calibration is a **documented FUTURE non-goal** — it appears in the nav as a
**disabled "Camera Calibration (coming soon)"** item.

---

## 1. Screen Inventory

### Global chrome (present on every screen)

| Element | Behaviour | Data source |
|---|---|---|
| **Machine-status indicator** | Always-visible pill: `Disconnected` / `Connecting` / `Idle` / `Run` / `Hold` / `Alarm`. Click → Jog/Align. Shows live `mpos` on hover. | WS `status` / `transport` frames; `GET /v1/machine/status` on load |
| **Nav** | Projects · Jog/Align · Run · _Camera Calibration (coming soon — disabled)_ | static |
| **Unlock action** | Shown only when state = `Alarm`; triggers `POST /v1/machine/unlock` (`$X`) after confirm | WS `status.state` |
| **Toast / error region** | Renders typed API errors (`error`, `message`, `details[]`) from the [error envelope](contracts/api.md#13-error-envelope-typed-hierarchy--http-fr-051); ARIA live region | all API responses |

The **Camera Calibration** nav item is rendered with `aria-disabled="true"`, is not
focus-activatable as a link, and shows a "coming soon" tooltip. It routes nowhere (future
non-goal per spec Non-Goals + FR placeholder).

---

### 1.1 Projects (list / upload / delete)

The landing screen. Lists every project; entry point to upload and delete.

| Region | Contents | API |
|---|---|---|
| Project list | Cards/rows of `Project` summary: `name`, `id`, `schemaVersion`, `operationCount`, `updatedAt` | `GET /v1/projects` → `{ projects: [...] }` |
| **Upload** | Drop zone / file picker for a `.zip` bundle (or individual asset). Choose/seed target `id` + `name` for a new project; or upload assets into an existing one | `POST /v1/projects` (create) then `POST /v1/projects/:id/assets` (`multipart/form-data`, untrusted) |
| **Delete** | Per-project delete button → **confirm dialog** (FR-033) | `DELETE /v1/projects/:id` → 204 |
| Open | Row click → **Project Detail** | route only |

- Upload is treated as **untrusted** (FR-005): the server validates MIME / size / zip-slip;
  the UI surfaces `validation_failed` `details[]` against the offending entry. No partial
  import is shown — a project appears only after a `201`.
- Delete of a project whose job is running returns **409 `conflict`**; the UI shows
  "Cannot delete — a job for this project is running" and keeps the project.

### 1.2 Project Detail (interactive preview + report + editable settings/placement)

Opened from a project row. Two panes: **interactive toolpath preview** and **operation
editor + report**.

| Region | Contents | API |
|---|---|---|
| Manifest load | Full `ProjectManifest` + `assets[]` | `GET /v1/projects/:id` → `{ manifest, assets }` |
| **Interactive preview** | Client-side toolpath rendered from render segments: engrave shaded by `power`, cut vs trace distinct, travels dashed; pan/zoom; bbox overlay (FR-016). Server PNG (`GET /v1/projects/:id/preview.png`) is the deterministic-equivalent fallback / export | `POST /v1/projects/:id/render` (segments + report); `GET …/preview.png` |
| **Report** | `bbox {minX,minY,maxX,maxY}`, `sizeMm {x,y}`, `operationCount`, `estimatedSeconds` (total + `perOperation[]`), engine `version`, `warnings[]` | from `render` `report` |
| **Operation editor** | Per `operations[]` entry: read-only `type` + `asset`; editable `settings.power`, `settings.speed`, `settings.passes`, type-specific extras (`lineInterval`/`dither`, `fillAngle`/`fillSpacing`); editable `placement.x/y/scale/rotation/anchor` (FR-032) | edits held in local form state |
| **Save** | Persists edited manifest back to `project.json`; re-renders preview/report after save | `PUT /v1/projects/:id` → `{ project }` (422 with field-level `details`) |
| **Validate** | Optional explicit check without rendering | `POST /v1/projects/:id/validate` |
| Go to Run | "Run this project" → **Run** screen (passes `id` + last `gcodeSha256`) | route |

- The UI **is not an editor** for the assets themselves (FR-032) — only `settings` +
  `placement` are editable; `type`/`asset` are fixed (managed by re-upload).
- On save, a `render_failed` (e.g. out-of-bounds in default `error` mode) is shown inline
  on the offending operation index; the manifest is **not** considered saved if `PUT` 422s.

### 1.3 Jog / Align (jog · home · center · live position + state)

Aligns a fixture before running. **All jog/home/center take the job lock briefly and 409
if a job is running**; targets are soft-limit clamped server-side (FR-026).

| Control | Behaviour | API |
|---|---|---|
| **Jog X / Y / Z** | +/- buttons per axis with a selectable **step** (e.g. 0.1 / 1 / 10 mm) and **feed** | `POST /v1/machine/jog` `{ mode:"relative", x?/y?/z?, feed? }` → `{ accepted, target, clamped, warnings }` |
| **Home** | `$H` homing cycle → **confirm dialog** (machine moves) | `POST /v1/machine/home` |
| **Go-to-center** | Absolute bed center (`bed.x/2`, `bed.y/2`), clamped | `POST /v1/machine/center` `{ feed? }` → `{ accepted, target }` |
| **Unlock** | `$X` (clear alarm), shown when `Alarm` → confirm | `POST /v1/machine/unlock` |
| **Live position** | `mpos: [x,y,z]` (mm) + `wco`, `feedSpeed` | WS `status` frames |
| **Live state** | `Idle`/`Run`/`Hold`/`Alarm`/`Jog`/`Home` … | WS `status.state` |

- If a jog request is **clamped** (`clamped:true` or non-empty `warnings`), the UI shows a
  non-blocking "clamped to bed" warning — never reports an out-of-bounds move (FR-026).
- A `409 machine_busy` (single-client bridge held elsewhere) shows "machine busy / in use";
  `502 transport_error` shows "laser not reachable".

### 1.4 Run (dry-run · frame · start · pause/resume · stop · live progress)

Runs a rendered project on the laser, safely, with live feedback (User Story 2). **Start
and stop require explicit confirmation; nothing auto-fires (FR-033).**

| Control | Behaviour | API | Confirm? |
|---|---|---|---|
| **Dry-run** | Validate + bbox/time, **no motion**; does not take job lock | `POST /v1/projects/:id/dry-run` → `{ bbox, sizeMm, estimatedSeconds, linesTotal, warnings }` | no |
| **Frame** | Trace job bbox at safe/low power (`power`/`feed`/`cycles`); takes job lock | `POST /v1/projects/:id/frame` → 202 `{ job state=framing }` | **yes** (machine moves) |
| **Start** | Render + stream a burn (char-counting). `expectGcodeSha256` from last preview → 409 if project changed | `POST /v1/projects/:id/job` → 202 `{ job state=running }` | **yes** (fires laser) |
| **Pause** | Feed-hold (`!`) | `POST /v1/jobs/:jobId/pause` → `{ job state=paused }` | no |
| **Resume** | Cycle-start (`~`) | `POST /v1/jobs/:jobId/resume` → `{ job state=running }` | no |
| **Stop** | Abort: feed-hold + `M5`, release connection; idempotent | `POST /v1/jobs/:jobId/stop` → `{ job state=stopped }` | **yes** (abort) |
| **Live progress** | `progress` (0..1 → %), `linesAcked` / `linesTotal`, `state` | WS `job` + `status` frames | — |
| Job history | Recent runs (result, GRBL errors, times) | `GET /v1/jobs?projectId=` | — |

- **Start** sends `expectGcodeSha256` (the hash from the Project Detail preview). If the
  fresh server render differs (project edited since preview), the server returns
  **409 `conflict`**; the UI prompts "Project changed since preview — re-render?".
- A `failed` job event (`grblError`, e.g. `error:9` / `ALARM:1`) surfaces the GRBL code and
  the abort message; the server has already done feed-hold + `M5` (FR-022).

---

## 2. Navigation Flow

```mermaid
flowchart TD
    Start([App load]) --> WS{{Open WS /v1/ws}}
    WS --> Projects[Projects<br/>list · upload · delete]

    Projects -->|open row| Detail[Project Detail<br/>preview · report · edit · save]
    Projects -->|upload .zip / asset| Projects
    Projects -->|delete + confirm| Projects

    Detail -->|Save manifest PUT| Detail
    Detail -->|Run this project| Run[Run<br/>dry-run · frame · start · pause/resume · stop]

    Projects -.nav.-> Jog[Jog / Align<br/>jog · home · center · live pos]
    Projects -.nav.-> Run
    Detail -.nav.-> Jog
    Run -.nav.-> Jog
    Jog -.nav.-> Run

    Projects -.nav.-> Cam[/Camera Calibration<br/>coming soon — disabled/]:::disabled

    StatusPill[[Machine-status indicator<br/>global, click → Jog/Align]] -.click.-> Jog

    classDef disabled fill:#eee,stroke:#999,stroke-dasharray:4 3,color:#777;
```

---

## 3. State Machines

### 3.1 Connection / machine-status indicator

Driven by WS `hello` / `status` / `transport` frames plus the one-shot
`GET /v1/machine/status` on load. The pill reflects GRBL `state`.

```mermaid
stateDiagram-v2
    [*] --> Disconnected
    Disconnected --> Connecting: open WS /v1/ws
    Connecting --> Idle: hello + first status (state=Idle, connected=true)
    Connecting --> Disconnected: WS error / transport frame connected=false

    state "Connected (live)" as Connected {
        [*] --> Idle
        Idle --> Run: status.state=Run
        Run --> Hold: status.state=Hold (feed-hold)
        Hold --> Run: status.state=Run (resume)
        Run --> Idle: status.state=Idle (job done)
        Idle --> Alarm: status.state=Alarm
        Run --> Alarm: status.state=Alarm (error/ALARM)
        Hold --> Alarm: status.state=Alarm
        Alarm --> Idle: unlock ($X) → status.state=Idle
    }

    Connected --> Connecting: transport frame connected=false (reconnect)
    Connecting --> Idle: reconnect → fresh hello
    Idle --> [*]
```

Notes:
- `Jog`/`Home`/`Door`/`Check`/`Unknown` GRBL states map to transient pill labels; `Jog`
  and `Home` display as activity, `Door`/`Unknown` display as a caution variant.
- On server restart, the client reconnects and the next `status` frame reflects the **real**
  machine state (reconciliation, api.md §8.4) — the UI never assumes a job is still owned.

### 3.2 Run-panel job lifecycle (as the user sees it)

The user-facing job machine, wired to confirmations (FR-033). Transitions are driven by
REST responses (the action) and confirmed by WS `job` event frames (`started`, `progress`,
`paused`, `resumed`, `completed`, `stopped`, `failed`).

```mermaid
stateDiagram-v2
    [*] --> Idle

    Idle --> DryRun: Dry-run (no confirm, no motion)
    DryRun --> Idle: report shown

    Idle --> Framing: Frame [confirm]
    Framing --> Idle: framing complete (job event completed)
    Framing --> Failed: job event failed (grblError)
    Framing --> Stopped: Stop [confirm]

    Idle --> Running: Start [confirm + expectGcodeSha256]
    Idle --> Idle: 409 conflict (hash mismatch → re-render prompt)

    Running --> Paused: Pause (feed-hold !)
    Paused --> Running: Resume (cycle-start ~)

    Running --> Done: job event completed
    Running --> Failed: job event failed (feed-hold + M5, grblError)
    Paused --> Failed: job event failed

    Running --> Stopped: Stop [confirm] (feed-hold + M5)
    Paused --> Stopped: Stop [confirm]

    Done --> [*]
    Failed --> [*]
    Stopped --> [*]
```

Confirmations (FR-033): **Frame**, **Start**, and **Stop** each open an explicit confirm
dialog before the REST call. **Dry-run**, **Pause**, **Resume** do not (no laser fire /
already-running mitigation). A `409 conflict` on Start (job already running **or** hash
mismatch) keeps the panel in `Idle` and surfaces the reason.

---

## 4. Field Validation

Client-side validation mirrors the server's Zod schema so the UI fails fast; the **server
is authoritative** (422 `validation_failed` with `details[]`). Bounds come from the
project's `machine.bed` (`x`, `y`, `z`).

### 4.1 Projects (create / upload)

| Field | Rule | Error message |
|---|---|---|
| `id` | required, `^[a-z0-9-_]+$`, unique, no path chars/traversal | "Use lowercase letters, numbers, `-`, `_` only." / (409) "A project with that id already exists." |
| `name` | required, non-empty | "Name is required." |
| upload `file` | MIME ∈ {png, jpeg, svg+xml, zip}; ≤ max bundle / per-asset size; no zip-slip | "Unsupported file type." / "File too large." / (422) `details[].message` e.g. "path escapes project dir" |

### 4.2 Project Detail — operation settings & placement

| Field | Rule | Error message |
|---|---|---|
| `settings.power` | number, **0 ≤ power ≤ 100** (percent) | "Power must be between 0 and 100." |
| `settings.speed` | number, **speed > 0** (mm/min) | "Speed must be greater than 0." |
| `settings.passes` | integer, **passes ≥ 1** | "Passes must be a whole number ≥ 1." |
| `settings.lineInterval` (raster) | number > 0 | "Line interval must be greater than 0." |
| `settings.dither` (raster) | enum (e.g. `atkinson`…) | "Choose a valid dither mode." |
| `settings.fillSpacing` (vector-fill) | number > 0 | "Fill spacing must be greater than 0." |
| `settings.fillAngle` (vector-fill) | number, −360..360 | "Fill angle must be between −360 and 360°." |
| `placement.x` | **0 ≤ x ≤ bed.x** (incl. scaled bbox within bed) | "X is outside the bed (0–{bed.x} mm)." |
| `placement.y` | **0 ≤ y ≤ bed.y** | "Y is outside the bed (0–{bed.y} mm)." |
| `placement.scale` | number > 0; scaled geometry must stay within bed | "Scale must be greater than 0." / "Scaled artwork exceeds the bed." |
| `placement.rotation` | number, −360..360 (deg) | "Rotation must be between −360 and 360°." |
| `placement.anchor` | enum (`bottom-left`…) | "Choose a valid anchor." |

> Out-of-bed geometry that passes per-field checks but fails at render is reported by the
> server as **422 `render_failed`** naming the operation index; shown inline on that op.

### 4.3 Jog / Align

| Field | Rule | Error message |
|---|---|---|
| jog `step` | number > 0 | "Step must be greater than 0." |
| jog `feed` | number > 0 | "Feed rate must be greater than 0." |
| jog target | within bed (server clamps) | (warning) "Clamped to bed limits." |
| any action while job running | blocked | (409) "A job is running — stop it before jogging." |

### 4.4 Run

| Field | Rule | Error message |
|---|---|---|
| frame `power` | 0 ≤ power ≤ 100 (low/safe default) | "Power must be between 0 and 100." |
| frame `feed` | number > 0 | "Feed rate must be greater than 0." |
| frame `cycles` | integer ≥ 1 | "Cycles must be a whole number ≥ 1." |
| start `expectGcodeSha256` | matches last preview render | (409) "Project changed since preview — re-render before starting." |
| start while running | blocked by job lock | (409) "A job is already running." |

---

## 5. Real-Time Update Requirements (WebSocket `/v1/ws`)

The UI opens one WS on load, sends `{ "type":"subscribe", "topics":["status","job"] }`,
and pings periodically. **WS is read-only** — all control actions go through REST so the
typed-error mapping + job lock apply uniformly (api.md §8.2).

| WS frame | Carries | Screens that react |
|---|---|---|
| `hello` | `version`, `pollIntervalMs`, `correlationId` | Global: marks connection `Connected`, sets poll cadence |
| `status` | `state`, `mpos`, `wco`, `feedSpeed`, `connected`, `progress?`, `ts` | **Global pill** (state); **Jog/Align** (live `mpos`/`wco`/`feedSpeed`/state); **Run** (`progress`, `state`) |
| `job` `started` | `jobId`, `projectId`, `linesTotal` | **Run**: enter `Running`/`Framing`, init progress bar |
| `job` `progress` | `progress` (0..1), `linesAcked` | **Run**: update % + `linesAcked/linesTotal` |
| `job` `paused` / `resumed` | `jobId` | **Run**: toggle Paused⇄Running, swap Pause/Resume buttons |
| `job` `completed` | `result:"completed"` | **Run**: → `Done`; refresh job history |
| `job` `stopped` | `result:"stopped"` | **Run**: → `Stopped` |
| `job` `failed` | `result:"failed"`, `grblError`, `message` | **Run**: → `Failed`, surface GRBL code; **Global**: pill → `Alarm` |
| `transport` | `connected:false`, `message` | **Global**: pill → `Disconnected`/`Connecting`; disable hardware actions |
| `pong` | — | keepalive |

Reactions:
- The **status pill** is the single source of truth for live machine state and is shown on
  every screen.
- The **Run** screen derives its lifecycle (`§3.2`) from REST responses **confirmed by** WS
  `job` events; progress comes only from WS (never polled by the UI).
- On `transport.connected=false`, hardware controls (jog/home/center/frame/start) are
  **disabled** until reconnect; the UI attempts WS reconnect and shows `Connecting`.
- After reconnect, the UI trusts the next `status` frame as ground truth (reconciliation,
  api.md §8.4) rather than its prior optimistic state.

---

## 6. Accessibility Basics

- **Keyboard jog**: jog buttons are real `<button>`s with arrow-key shortcuts (←/→ = X,
  ↑/↓ = Y, PageUp/PageDown = Z) active only while the jog pad has focus; `Esc` blurs.
  Step/feed are keyboard-adjustable. Holding does not auto-repeat-fire the laser (single
  discrete jog per activation).
- **Focus states**: every interactive control has a visible focus ring; logical tab order;
  no focus traps except inside modal confirm dialogs.
- **Confirm dialogs** (Frame / Start / Stop / Delete / Home / Unlock): `role="alertdialog"`,
  focus moves to the dialog on open and returns to the trigger on close, `Esc` cancels,
  the **destructive action is not the default-focused button** (cancel is), and the
  laser-firing action is clearly labelled.
- **Status announced**: the machine-status pill and job state/progress live in an ARIA live
  region (`aria-live="polite"` for state/progress, `aria-live="assertive"` for `Alarm` /
  `failed`) so changes are announced to screen readers. Progress bar exposes
  `aria-valuenow`/`aria-valuemax`.
- **Errors announced**: the toast/error region is an `aria-live` region; field errors are
  associated with inputs via `aria-describedby` and `aria-invalid`.
- **Disabled nav**: "Camera Calibration (coming soon)" is `aria-disabled="true"` and
  removed from the tab sequence; its tooltip text is available to assistive tech.

---

## 7. Screen → API → Real-time Summary

| Screen | Primary REST | Live (WS) |
|---|---|---|
| Projects | `GET/POST /v1/projects`, `POST …/assets`, `DELETE …` | status pill |
| Project Detail | `GET/PUT /v1/projects/:id`, `POST …/render`, `…/validate`, `GET …/preview.png` | status pill |
| Jog / Align | `POST /v1/machine/jog`, `…/home`, `…/center`, `…/unlock`, `GET /v1/machine/status` | `status` (mpos/state) |
| Run | `POST …/dry-run`, `…/frame`, `…/job`, `/v1/jobs/:jobId/{pause,resume,stop}`, `GET /v1/jobs` | `job` events + `status` (progress) |

---

## 8. Safety Invariants Reflected in the UI (FR-033)

1. **Nothing auto-fires the laser.** Frame and Start are explicit, separately-confirmed
   actions; there is no "auto-run after render".
2. **Destructive actions confirm**: Start, Stop, Delete (and Home/Unlock as they move/clear
   the machine) require an explicit confirm dialog.
3. **Single job lock**: while a job is active, jog/home/center/frame/second-start are
   disabled or 409; the UI never lets the user issue a conflicting hardware action.
4. **Abort surfaces truthfully**: `failed`/`stopped` job events show the GRBL code; the UI
   never claims success on an aborted/failed stream.

---

## 9. E2E Coverage Mandate

Per **FR-030** and **SC-006**, **every flow in this document MUST have a passing E2E test**
(mcp-browser, headless Chromium on Linux) driving the real REST + WS API against a **fake
Transport** — no real hardware. At minimum:

| Flow | E2E assertion |
|---|---|
| Projects: list / upload bundle / delete (+ confirm) | uploaded project appears; invalid bundle rejected with `details`; delete needs confirm; running-project delete → 409 |
| Project Detail: preview + report; edit settings/placement; save | report shows bbox/size/time; edited `power`/`speed`/`passes`/placement persists via `PUT`; invalid field → inline error |
| Project Detail: out-of-bed placement | save → 422 `render_failed`/`validation_failed` on correct op index |
| Jog/Align: jog X/Y/Z, home, go-to-center; live position/state | jog updates `mpos` via WS; clamp warning surfaced; jog-while-running → 409 |
| Run: dry-run → frame → start → pause → resume → stop | lifecycle transitions match `§3.2`; confirms fire for frame/start/stop; live `progress%` over WS |
| Run: abort path | injected `error:`/`ALARM:` → `failed` event with `grblError`; pill → `Alarm` |
| Connection state machine | WS disconnect → `Disconnected`/`Connecting`; reconnect reconciles to real `status` |
| Confirmations & a11y | Start/Stop/Delete confirm dialogs; keyboard jog; status announced via live region |
| Camera Calibration nav | item is disabled, not focusable, routes nowhere |

These E2E tests are the executable contract for this document; if a flow changes here, its
mcp-browser test changes with it.
