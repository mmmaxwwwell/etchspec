# Workflows — etchspec platform

One workflow → one E2E test, scripted at selector + network granularity. Source of truth
for Phase 7's E2E suite. UI workflows run against the **server booted with the fake-machine
profile** (no real laser); the fake Transport scripts GRBL `ok`/`error:`/`ALARM:`/status so
flows are deterministic. Real-hardware burns are a manual, framed, low-power smoke test, not
part of the automated suite.

## Personas

- **Developer** (`W-DEV-*`): a human running etchspec locally via `pnpm dev` (Vite UI + Fastify
  server + watch), editing engine/UI code with fast feedback.
- **Sysadmin** (`W-SYS-*`): a human running the built artifact (`pnpm build` then the server)
  on a trusted LAN — config, machine profile, restart recovery, logs, shutdown safety.
- **Maker** (`W-MAKER-*`): the end user driving the laser through the **web UI** — manage
  projects, preview, jog/align, run + monitor jobs. The primary end-user persona.
- **Agent** (`W-AGENT-*`): an MCP client (or integrator) driving etchspec through the **two MCP
  servers** — never sees the UI. First-class because MCP parity is constitutional (FR-040..042);
  the machine server is runnable standalone to drive a locally-connected laser.

Maker and Agent are split because they exercise entirely different surfaces (DOM+WS vs MCP
stdio) and assert different things, even when the underlying capability is identical.

## Coverage matrix

| Persona | Workflows | Touches |
|---|---|---|
| Developer | W-DEV-1..4 | plan.md DX, FR-050/052 |
| Sysadmin | W-SYS-1..5 | FR-052/053/054/055/056, SC-008/009 |
| Maker | W-MAKER-1..9 | US1, US2, US3; FR-001..033; SC-001..006 |
| Agent | W-AGENT-1..6 | US4; FR-040..042; SC-007; (+ safety SC-003/005) |

## Cross-cutting assertions

Referenced as `[CC-N]` from steps:

- **CC-1**: No console errors/warnings throughout a UI workflow.
- **CC-2**: On the first rendered page, at least one applied CSS utility class has a resolved
  non-transparent computed style (catches dropped/broken CSS build).
- **CC-3**: No request to a `5xx` and no unexpected `4xx`; no `role="alert"` unless the step
  expects one.
- **CC-4**: Every hardware/destructive action (start, stop, delete) is gated by an explicit
  confirm dialog (`role="alertdialog"`); nothing fires the laser without it (FR-033).
- **CC-5**: The control connection is released after each machine operation (a subsequent
  `machine.status` succeeds — proving no lingering single-client hold).

---

## Developer workflows

### W-DEV-1 — Cold `pnpm dev` produces a working UI

**Persona**: developer
**Touches**: plan.md DX, FR-030
**Trigger**: dev runs `pnpm dev` in the repo devShell.
**Preconditions**: `nix develop` active; ports free; no built artifact required.
**Bypass paths**: no real laser; fake-machine profile; no auth.

**Steps**:
1. **Action**: run `pnpm dev`; open the printed local URL.
   **Expected DOM**: a nav with links `Projects`, `Jog/Align`, and a disabled
   `Camera Calibration (coming soon)` item (`aria-disabled="true"`); a global machine-status
   pill `role="status"` showing `connecting` then `idle` (fake profile). [CC-2]
   **Expected network**: `GET /v1/projects` → 200 (array); WS upgrade to `/v1/ws` → 101;
   first status frame received.
   **Negative assertions**: [CC-1][CC-3] no `/api/error`.
2. **Action**: edit a UI source file (change a label), save.
   **Expected DOM**: HMR applies; new label visible without full reload; status pill unchanged.
   **Expected network**: Vite HMR ws message; no full document reload.
   **Negative**: no console error overlay.

**Edge cases**:
- E1: server port busy → `pnpm dev` exits with a readable "port in use" message, not a stack trace.

**Performance budget**: UI FCP ≤ 10 s cold (Vite dev).
**Test command**: `pnpm --filter @etchspec/web test:e2e -- --grep W-DEV-1`

### W-DEV-2 — `pnpm test` runs unit + golden + integration green
**Persona**: developer · **Touches**: SC-001/003/007
**Trigger**: `pnpm test`. **Preconditions**: devShell.
**Steps**: run `pnpm test` → exits 0; structured JSON report written; golden determinism test
present and passing; coverage collected. **Negative**: no skipped-because-environment tests.
**Budget**: full unit+golden+integration ≤ 90 s. **Test command**: `pnpm test`.

### W-DEV-3 — Engine golden test catches nondeterminism
**Persona**: developer · **Touches**: FR-011, SC-001
**Trigger**: dev changes an emitter that alters output. **Steps**: `pnpm test:golden` →
the changed sample's gcode SHA mismatches the committed golden → test fails with a diff;
reverting → green; re-rendering the same project twice in one run → identical bytes.
**Test command**: `pnpm test:golden`.

### W-DEV-4 — `pnpm typecheck` + `pnpm lint` clean
**Persona**: developer · **Touches**: plan.md DX
**Steps**: both exit 0 across all workspace packages; introducing a type error fails typecheck
with the file/line. **Test command**: `pnpm typecheck && pnpm lint`.

---

## Sysadmin workflows

### W-SYS-1 — `pnpm build` then start serves the same UI
**Persona**: sysadmin · **Touches**: plan.md, FR-055
**Trigger**: `pnpm build && node apps/server/dist/main.js`.
**Preconditions**: config file present with a machine profile; projects dir path set.
**Steps**: build exits 0 with no warnings; server boots; `GET /health` → 200
`{status:"ok"}`; `GET /ready` → 200 once the (fake) transport reachability check passes;
the served UI is functionally identical to dev. **Negative**: server never reports "ready"
while init is in progress. **Budget**: prod FCP ≤ 2 s. **Test command**:
`pnpm test:e2e -- --grep W-SYS-1`.

### W-SYS-2 — Config knobs: default, non-default, invalid
**Persona**: sysadmin · **Touches**: FR-052
**Steps**: (a) default config boots with the documented bed 400×392/spindle 1000 profile;
(b) a non-default machine profile (different bed/port/transport) is reflected in
`GET /v1/projects`-adjacent machine info and in jog clamping; (c) an invalid config
(power range, missing transport) **fails fast** at boot with a readable error naming the field,
non-zero exit. **Test command**: `pnpm test:e2e -- --grep W-SYS-2`.

### W-SYS-3 — First-run is idempotent
**Persona**: sysadmin · **Touches**: FR-056
**Steps**: first boot creates the projects dir + SQLite schema (migrations run); second boot is
a no-op (no duplicate migration, existing data intact); deleting the DB and rebooting recreates
it. **Test command**: `pnpm test:e2e -- --grep W-SYS-3`.

### W-SYS-4 — Graceful shutdown aborts an in-flight job safely
**Persona**: sysadmin · **Touches**: FR-054, SC-009
**Trigger**: SIGTERM while a job streams over the fake Transport.
**Steps**: send SIGTERM mid-job → server feed-holds + sends `M5`, marks the job `failed`/`stopped`
in SQLite, releases the transport, closes WS, flushes logs, exits within the 30 s timeout. A
subsequent boot reconciles (no job left "running"). **Negative**: no orphaned transport hold;
next boot's `machine.status` succeeds. **Test command**: `pnpm test:e2e -- --grep W-SYS-4`.

### W-SYS-5 — Logs + security scan
**Persona**: sysadmin · **Touches**: FR-050/053, SC-008
**Steps**: server emits structured JSON logs with correlation IDs to the configured sink; CI
Tier-1 scan (dep audit + gitleaks + SAST) reports 0 critical vulns and 0 secrets. **Test
command**: `pnpm pre-pr` (security stage) + log assertion in `--grep W-SYS-5`.

---

## Maker workflows

### W-MAKER-1 — Upload a project bundle (valid)
**Persona**: maker · **Touches**: US3, FR-001/004/005, SC-002
**Trigger**: maker clicks `Upload Project` on the Projects screen and picks a valid bundle (zip
of folder + project.json + assets/).
**Preconditions**: server up (fake profile); projects list rendered.
**Bypass paths**: no laser; no auth.

**Steps**:
1. **Action**: click button `role="button"` name `Upload Project`; choose `coaster.zip`.
   **Expected DOM**: a progress indicator, then a new card `role="article"` with the project
   name `Slate Coaster` appears in the list. [CC-2]
   **Expected network**: `POST /v1/projects` (multipart) → 201 `{id,name,...}`; list refetch
   `GET /v1/projects` → 200 includes the new id.
   **Negative**: [CC-1][CC-3] no validation error toast.

**Edge cases** (each its own E2E):
- E1: bundle missing `project.json` → `POST` → 422 `validation_failed`; UI shows the field error
  message; **no** card added; no partial import.
- E2: bundle with `operations[2].asset` not in assets/ → 422 naming `operations[2].asset`.
- E3: zip-slip entry (`../evil`) → 422 rejected; nothing written outside the project dir.
- E4: non-image asset MIME / oversize → 422 with the offending file named.

**Budget**: upload+validate of a small bundle ≤ 2 s. **Test command**:
`pnpm test:e2e -- --grep W-MAKER-1`.

### W-MAKER-2 — Preview a project (deterministic toolpath + report)
**Persona**: maker · **Touches**: US1, FR-010/014/016, SC-001
**Trigger**: maker opens a project card.
**Steps**:
1. **Action**: click the `Slate Coaster` card.
   **Expected DOM**: a Project Detail view with an interactive toolpath preview
   (`role="img"` or canvas with `aria-label` describing bbox), and a report region showing
   `size` (mm), `bbox`, and estimated `time`; an ordered list of operations with their `type`.
   **Expected network**: `POST /v1/projects/{id}/render` → 200 `{report,previewUrl}` (or
   `GET .../preview`).
   **Negative**: [CC-1][CC-3].
2. **Action**: re-open / re-render.
   **Expected**: identical report values (determinism observable to the user).

**Budget**: render+preview ≤ 2 s. **Test command**: `pnpm test:e2e -- --grep W-MAKER-2`.

### W-MAKER-3 — Edit per-operation settings + placement, save
**Persona**: maker · **Touches**: FR-003/032
**Steps**: in Project Detail, change operation 1 `power` to 35, `speed` to 1200, `passes` to 1,
and nudge `placement.x`; click `Save`. **Expected network**: `PUT /v1/projects/{id}` → 200;
re-render reflects new values in the report. **Validation**: power must be 0–100 (entering 150
shows inline error `power must be between 0 and 100`, save disabled); speed > 0; passes ≥ 1;
placement keeping geometry within bed (else inline `out of bed bounds`). **Test command**:
`pnpm test:e2e -- --grep W-MAKER-3`.

### W-MAKER-4 — Jog / home / go-to-center with live status
**Persona**: maker · **Touches**: US3, FR-026/027, SC-004
**Trigger**: maker opens Jog/Align.
**Steps**:
1. **Action**: click `Home`.
   **Expected DOM**: status pill transitions; live `MPos` region updates from WS frames.
   **Expected network**: `POST /v1/machine/home` → 200; WS status frames continue.
2. **Action**: click `Go to Center`.
   **Expected network**: `POST /v1/machine/center` → 200 `{target:{x:200,y:196}}` (bed/2);
   live position approaches center.
3. **Action**: jog `X +10`.
   **Expected network**: `POST /v1/machine/jog` → 200; **jog past bed clamps** — requesting
   X beyond 400 is clamped and reported, never exceeds the bed. [CC-5]
**Negative**: no laser fire (no `M3/M4` in jog); [CC-1].
**Budget**: action→first status reflecting it ≤ 500 ms. **Test command**:
`pnpm test:e2e -- --grep W-MAKER-4`.

### W-MAKER-5 — Dry-run a job (no motion)
**Persona**: maker · **Touches**: FR-024
**Steps**: in the Run panel, click `Dry Run`. **Expected network**: `POST /v1/jobs/dry-run`
→ 200 `{bbox,estTime,ok}`; **no** machine motion commands stream (fake Transport sees no `G1`).
DOM shows the validated bbox/time. **Test command**: `pnpm test:e2e -- --grep W-MAKER-5`.

### W-MAKER-6 — Frame a job (physical preview at safe power)
**Persona**: maker · **Touches**: FR-024/033
**Steps**: click `Frame` → confirm dialog [CC-4] → on confirm `POST /v1/jobs/frame` → 200; the
fake Transport receives a bbox-rectangle trace at low/safe power (assert the streamed program is
the 4-corner outline, S at the configured frame power, returns to start). Cancelling the confirm
does nothing. **Test command**: `pnpm test:e2e -- --grep W-MAKER-6`.

### W-MAKER-7 — Run a job to completion with live progress
**Persona**: maker · **Touches**: US2, FR-021/025/027, SC-003
**Trigger**: maker clicks `Start`.
**Steps**:
1. **Action**: click `Start` → confirm dialog [CC-4] → confirm.
   **Expected DOM**: run state → `running`; a `role="progressbar"` advances 0→100%.
   **Expected network**: `POST /v1/jobs/start` → 202 `{jobId}`; WS emits job events +
   `progress` frames; on completion run state → `done`.
   **Negative**: no `error`/`alert`; connection released after [CC-5].
2. **Verify**: `GET /v1/jobs/{jobId}` (or history screen) shows the run persisted with result
   `completed` and the gcode SHA.

**Edge cases**:
- E1: `Pause` mid-job → `POST /v1/jobs/{id}/pause` → 200, state `paused`, progress halts;
  `Resume` → continues from the same %.
- E2: `Stop` mid-job → confirm → `POST /v1/jobs/{id}/stop` → 200; feed-hold + `M5`; state
  `stopped`; persisted as stopped.
- E3: fake Transport injects `error:9` mid-stream → job aborts (feed-hold + `M5`), run state
  `failed`, the GRBL code shown; connection released.
- E4: machine busy (single-client held) at `Start` → 409/`machine_busy` shown, no job created.

**Budget**: `Start` click → first `progress` frame ≤ 1 s. **Test command**:
`pnpm test:e2e -- --grep W-MAKER-7`.

### W-MAKER-8 — Concurrent start is rejected (single job lock)
**Persona**: maker · **Touches**: FR-025, SC-005
**Steps**: with a job running, attempt a second `Start` (second tab) → `409 job_already_running`;
exactly one job runs. **Test command**: `pnpm test:e2e -- --grep W-MAKER-8`.

### W-MAKER-9 — Delete a project
**Persona**: maker · **Touches**: FR-031/033
**Steps**: click `Delete` on a card → confirm dialog [CC-4] → `DELETE /v1/projects/{id}` → 200;
card removed; project folder gone; cancelling deletes nothing. **Test command**:
`pnpm test:e2e -- --grep W-MAKER-9`.

---

## Agent workflows

These run the real MCP protocol over stdio against each server (authoring server hardware-free;
machine server against a fake Transport). Assertions are tool-result shape + parity with REST.

### W-AGENT-1 — Authoring: create + validate + list a project
**Persona**: agent · **Touches**: US4, FR-040, SC-007
**Steps**: spawn the authoring MCP server; call `projects.create` with a project payload →
result `{id}`; `projects.validate` on a deliberately-broken project → structured validation
error matching the REST 422 body; `projects.list` → includes the id. **Negative**: authoring
server exposes **no** machine/job tools. **Test command**:
`pnpm test:integration -- --grep W-AGENT-1`.

### W-AGENT-2 — Authoring: render parity with REST
**Persona**: agent · **Touches**: FR-041, SC-001/007
**Steps**: `render` tool on `samples/coaster` → gcode + report; assert the gcode SHA equals the
golden AND equals the REST `/render` output for the same project (byte-identical parity).
**Test command**: `pnpm test:integration -- --grep W-AGENT-2`.

### W-AGENT-3 — Machine: status / dry-run / frame (standalone server)
**Persona**: agent · **Touches**: FR-042, FR-024
**Steps**: spawn the machine MCP server **standalone** (no web server running) against a fake
Transport; `machine.status` → `<Idle|...>`-derived struct; `job.dryRun` → bbox/time, no motion;
`job.frame` → bbox outline streamed at safe power. [CC-5] connection released between calls.
**Test command**: `pnpm test:integration -- --grep W-AGENT-3`.

### W-AGENT-4 — Machine: full job lifecycle + abort-on-error
**Persona**: agent · **Touches**: US2/US4, FR-021/022/025, SC-003
**Steps**: `job.start` → `machine.subscribe` streams progress; `job.pause`/`job.resume`;
inject `ALARM:1` via fake Transport → job aborts (feed-hold + `M5`), result `failed`, GRBL code
surfaced; history row persisted. **Test command**: `pnpm test:integration -- --grep W-AGENT-4`.

### W-AGENT-5 — Jog / home / center via MCP, soft-limit clamped
**Persona**: agent · **Touches**: FR-026, SC-004
**Steps**: `jog.home`, `jog.center` → target `{x:200,y:196}`, `jog.move` past bed → clamped
result. Parity with the REST `/machine/*` endpoints. **Test command**:
`pnpm test:integration -- --grep W-AGENT-5`.

### W-AGENT-6 — Cross-surface job lock (UI + MCP)
**Persona**: agent · **Touches**: FR-023/025/042, SC-005
**Steps**: start a job via REST, then attempt `job.start` via the machine MCP server → rejected
`job_already_running`; only one job runs; after it ends, MCP start succeeds. Proves UI and MCP
share one lock + one core (IC-004). **Test command**:
`pnpm test:integration -- --grep W-AGENT-6`.
