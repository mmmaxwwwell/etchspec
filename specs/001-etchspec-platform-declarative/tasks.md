# Tasks: etchspec platform

**Input**: design docs in `/specs/001-etchspec-platform-declarative/`
**Prerequisites**: spec.md, plan.md, research.md, data-model.md, contracts/, UI_FLOW.md, workflows.md

**Approach**: Fix-validate loop. Each phase: build → test → lint → security scan → read
`test-logs/` failures → fix code → re-run until green. Unit tests ship in the same task as the
code. Integration tests at module-stable points. E2E (one task per workflow) in a late phase.
**Preset**: public. **Nix**: yes — Phase 1 task T001 creates the flake devShell.

**Legend**: `[P]` parallel-safe (distinct files + no shared singleton). `[needs: gh]` GitHub CLI.
`[needs: mcp-browser, e2e-loop]` runner-managed browser E2E. `[produces/consumes: IC-xxx]`
interface contract. Tasks cite `[FR-xxx]` / `[W-xxx]` / `[SC-xxx]`.

**Non-Goals reminder** (see spec.md): no art/vector editor, no camera calibration, no multi-user
auth, no non-GRBL/DXF/AI/PDF, no deployment/host concerns. Skip anything matching these.

---

## Phase 1 — Setup & Test Infrastructure

- [ ] **T001** Create `flake.nix` devShell + `.envrc` (`use flake`) [plan DX]
  Done when: devShell provides node 22, pnpm, and the test/lint toolchain; `nix develop -c node --version` prints v22; `.direnv/` gitignored; `flake.lock` committed; code-review-graph already wired (keep).
- [ ] **T002** Scaffold pnpm monorepo: `pnpm-workspace.yaml`, root `package.json` scripts (`dev`,`build`,`test`,`test:golden`,`test:e2e`,`lint`,`typecheck`,`pre-pr`), `tsconfig.base.json`, package dirs per plan (`packages/{types,engine,project,transport,jobcontrol,config}`, `apps/{server,web}`, `mcp/{authoring,machine}`).
  Done when: `pnpm install` succeeds with `--ignore-scripts`; `pnpm -r exec true` lists all workspaces; `pnpm typecheck` runs (no errors on empty packages).
- [ ] **T003** `@etchspec/types`: Zod schemas (Project, Operation discriminated union by `type`, settings per type, Placement, MachineProfile, Job) → exported TS types + JSON Schema export + MCP input schemas [FR-002/003] [produces: IC-001, IC-007]
  Done when: `@etchspec/types` exports the project schema; a test asserts the exported JSON Schema is **byte-equal** to `contracts/project.schema.json` (the published contract); the sample manifests in `samples/` validate; an invalid manifest fails with the field path.
- [ ] **T004** [P] Vitest config + structured JSON reporter to `test-logs/`; coverage (c8) wired into `pnpm test`; `test-logs/` gitignored [plan testing]
  Done when: `pnpm test` writes a machine-readable report to `test-logs/`; coverage summary produced; a trivial passing test runs in every package.
- [ ] **T005** [P] Sample projects as golden fixtures: `samples/coaster/` (raster engrave + cut), `samples/box/` (cut + trace + vector-fill), each folder + `project.json` + assets [FR-001] [SC-001]
  Done when: both validate against `@etchspec/types`; committed; referenced by golden tests later.
- [ ] **T006** [P] Fake-machine profile + scripted fake Transport fixture (emits `ok`/`error:N`/`ALARM:N`/`<...>` status on demand) for hardware-free tests [FR-020] [produces: IC-002]
  Done when: a unit test drives the fake Transport through a connect→send-line→ok→status→close cycle; it can be scripted to inject an error at line N.

## Phase 2 — Foundational Infrastructure

- [ ] **T010** `@etchspec/config`: TOML 3-layer precedence (defaults → file → env), fail-fast validation, machine profile is config, secrets via env only [FR-052]
  Done when: loading with no file uses documented defaults (bed 400×392, spindleMax 1000); a file overrides; env overrides file; an invalid profile (power range, missing transport) exits non-zero naming the field; unit tests cover all three layers + the failure.
- [ ] **T011** [P] Pino structured logging: 5 levels, JSON, correlation IDs threaded through server + MCP; destination configurable [FR-050]
  Done when: a request/tool-call emits a JSON log line with a correlation id; level configurable; unit test asserts shape.
- [ ] **T012** [P] Typed error hierarchy (AppError → Validation/NotFound/Conflict/MachineBusy/Transport/Render) with codes + HTTP mappings; boundary catch-all [FR-051]
  Done when: each error maps to its documented HTTP status (e.g. Validation→422, MachineBusy→409, Transport→502); unhandled exceptions caught at the server boundary and logged; unit tests per mapping.
- [ ] **T013** SQLite (better-sqlite3) history store + forward-only migration runner; `job` + `job_event` + `schema_migration` tables per data-model.md; restart reconciliation [FR-028/056] [produces: IC-006]
  Done when: first boot creates schema; second boot is a no-op; inserting a job + events round-trips; on boot any job left `running` is reconciled (not assumed running); unit tests cover migrate-idempotency + reconcile.
- [ ] **T014** [P] Graceful shutdown scaffold (SIGTERM/SIGINT): ordered cleanup hooks, 30s timeout [FR-054]
  Done when: a registered hook runs on signal; timeout enforced; (job-abort hook wired in T032); unit test triggers the sequence.
- [ ] **T015** [P] `/health` + `/ready` (ready includes cached transport-reachability) on the server; MCP servers expose a status/ping tool [FR-055]
  Done when: `/health`→200 always; `/ready`→200 only when init complete + transport check cached-ok; never "ready" mid-init; tests cover both.
- [ ] **T016** [needs: gh] GitHub Actions CI: lint, typecheck, unit, golden, integration, e2e (added later), security (Tier-1: dep audit + gitleaks + SAST) [FR-053] [SC-008]
  Done when: workflow runs on push/PR; jobs green on the scaffold; security job uploads SARIF; `security-events: write` set.
- [ ] **T017** [P] `scripts/security-scan.sh` (gitleaks + SAST + dep audit → `test-logs/security/summary.json`); add scanners to flake devShell [FR-053]
  Done when: the script runs locally, writes JSON summary, exits non-zero on a planted secret; `test-logs/security/` gitignored.
- [ ] **T018** `pre-pr` target: typecheck + lint + unit + golden + integration + security in one command [plan pre-PR]
  Done when: `pnpm pre-pr` runs all stages and fails if any fails; documented in README later.

## Phase 3 — Engine (User Story 1, P1) — deterministic render

- [ ] **T020** `@etchspec/project` loader: folder → LoadedProject (decode raster via pure-JS pngjs/jpeg, flatten SVG with fixed-tolerance subdivision, validate against schema) + untrusted-upload guard (MIME allowlist, size caps, zip-slip/traversal rejection, never execute content) [FR-001/004/005] [SC-002] [produces: IC-005]
  Done when: valid sample loads; missing-asset / bad-schema / traversal / bad-MIME / oversize each rejected with a precise field error and **no partial import**; image decode is deterministic (same bytes → same pixels, asserted by hash); unit tests cover all cases.
- [ ] **T021** G-code formatter (determinism core): single `fmtNum` (X/Y/Z/I/J=3dp, F=0dp, S=0dp, leading zero for |n|<1, strip `-0.000`, never exponential; `toFixed` banned), canonical word order, fixed `G21 G90 M5 S0` preamble + park/`M5` footer, content-hash header (no clock) [FR-011/015] [consumes: IC-001]
  Done when: formatter unit tests pin exact strings for representative moves; emitting the same model twice is byte-identical; `-0` never appears.
- [ ] **T022** [P] Engine: `render(LoadedProject) → {gcode, preview, report}` pure/sync skeleton + report (bbox, size mm, per-op + total time, op count) + soft-limit bed check (out-of-bounds → RenderError; `clamp` mode warns) [FR-010/013/014] [produces: IC-003]
  Done when: render is side-effect-free (no I/O/clock/rng — enforced by a test that stubs Date/Math.random and asserts unused); report fields correct on samples; out-of-bounds geometry errors; unit tests.
- [ ] **T023** [P] Emitter: **engrave-raster** (boustrophedon scan, S per pixel darkness × maxPower, laser off on travels, overscan/lineInterval/dither per settings) [FR-012] [consumes: IC-001]
  Done when: a small known raster emits the expected scan pattern (golden); travels carry S0/M5; unit + golden tests.
- [ ] **T024** [P] Emitter: **cut** (vector path follow at power/speed, configurable passes) [FR-012]
  Done when: a sample SVG path emits G1 contour at the configured S/F for N passes; golden test.
- [ ] **T025** [P] Emitter: **trace/score** (vector path follow at low power) [FR-012]
  Done when: trace emits at the configured low power; distinct from cut in the preview classification; golden test.
- [ ] **T026** [P] Emitter: **engrave-vector-fill** (hatch/offset fill of closed shapes, hatchAngle/hatchSpacing) [FR-012]
  Done when: a closed shape fills with deterministic hatching at the given angle/spacing; golden test.
- [ ] **T027** Preview renderer: toolpath → image (engrave shaded by power, cut vs trace distinct, travels dashed, bbox + size + time annotated); deterministic enough to snapshot structurally [FR-016]
  Done when: preview produced for both samples; cut/trace/engrave/travel visually distinguishable; (byte-identity NOT required for preview, only gcode).
- [ ] **T028** Golden determinism tests for both samples: project → committed gcode SHA; re-render identical [SC-001]
  Done when: `pnpm test:golden` passes; committed golden SHAs; a deliberate emitter change fails the test with a diff (W-DEV-3).
- [ ] **T029** Critical-path checkpoint (Phase 3): load sample → render → preview + report, end-to-end in one integration test [Critical Path] [W-MAKER-2]
  Done when: integration test exercises loader+engine+preview together on a sample and asserts report + gcode SHA.

## Phase 4 — Transport + Job control (User Story 2, P1)

- [ ] **T030** `@etchspec/transport`: `Transport` interface + TCP (`node:net`) + USB-serial (`serialport`) + fake impls; single-client semantics; **never `0x18` on connect, use `$X`**; status `?` parse → struct (port reference/python-prototype) [FR-020/023] [produces: IC-002]
  Done when: fake + TCP impls satisfy the interface; status parser unit-tested against the reference `<Idle|MPos...>` line; connecting twice surfaces a MachineBusy-style error, not a hang; never emits `0x18`.
- [ ] **T031** Char-counting streamer (RX buffer bound; refill on each `ok`); progress events; abort on `error:`/`ALARM:` (feed-hold + `M5` + release) [FR-021/022] [consumes: IC-002] [SC-003]
  Done when: streaming a program over the fake Transport respects the RX bound, emits monotonic progress, and on injected `error:`/`ALARM:` issues `!` + `M5` and releases; unit + integration tests.
- [ ] **T032** `@etchspec/jobcontrol` core: job lifecycle (queued→running⇄paused→done|failed|stopped) + **single job lock**, status poll (~4Hz), persist run + events to SQLite, wire job-abort into shutdown hook [FR-025/027/028/054] [produces: IC-004] [consumes: IC-002, IC-006] [SC-005/009]
  Done when: start/pause/resume/stop transitions work over the fake Transport; a second concurrent start is rejected `job_already_running`; runs persisted with result + gcode SHA; SIGTERM mid-job aborts safely (SC-009); integration tests.
- [ ] **T033** [P] Dry-run (validate + bbox/time, no motion) + Frame (trace bbox at safe/low power) in jobcontrol [FR-024]
  Done when: dry-run streams **no** motion and returns bbox/time; frame streams exactly the 4-corner outline at the configured safe power and returns to start; unit + integration tests.
- [ ] **T034** [P] Jog (bounded + soft-limit clamp to bed), home (`$H`), unlock (`$X`), go-to-center (`bedX/2,bedY/2`) [FR-026] [SC-004]
  Done when: jog past bed clamps and reports the clamped target; center computes from the profile; home/unlock issue the right system commands; unit tests for clamp math + integration over fake Transport.
- [ ] **T035** Integration: full lifecycle over fake Transport — dry-run → frame → start → pause → resume → stop, abort-on-error, job lock, persistence [SC-003/005] [W-AGENT-4]
  Done when: one integration test walks the whole chain and asserts states, progress, abort, lock, and SQLite rows.

## Phase 5 — Server + MCP (User Story 4 + API surface, P2)

- [ ] **T040** Fastify server: REST endpoints per contracts/api.md (projects CRUD + multipart upload, render/preview, dry-run, frame, jobs start/pause/resume/stop, machine jog/home/center/status) over the jobcontrol core + engine; security headers + restrictive CORS [FR-031/041/053] [consumes: IC-003, IC-004]
  Done when: every documented endpoint returns the documented status codes + body shapes (incl. error mappings); upload guard enforced (T020); contract-shaped integration tests per endpoint.
- [ ] **T041** WebSocket `/v1/ws`: server polls GRBL status, pushes state + progress + job events; read-only stream (control via REST) [FR-027] [consumes: IC-004]
  Done when: a client receives status frames + progress during a job over the fake Transport; field names match api.md; integration test asserts frame shape + ordering.
- [ ] **T042** [P] Authoring MCP server (`@modelcontextprotocol/sdk`, stdio): tools `projects.list/get/create/validate/delete`, `render`, `preview` — **no hardware** [FR-040] [consumes: IC-001, IC-003]
  Done when: each tool callable over the real MCP protocol; inputs validated by the shared Zod schemas; results match the equivalent REST responses; no machine/job tools present; integration test over stdio.
- [ ] **T043** Machine-control MCP server (stdio), **runnable standalone**: tools `machine.status/subscribe`, `job.dryRun/frame/start/pause/resume/stop`, `jog.move/home/center` over the SAME jobcontrol core (same lock + safety) [FR-040/042] [consumes: IC-004] [SC-005/007]
  Done when: tools callable standalone (no web server) against the fake Transport; honors the single job lock shared with the server; safety paths (abort, clamp) enforced; integration test over stdio.
- [ ] **T044** Integration: MCP↔REST parity — for each capability, the MCP tool result equals the REST result against the same fake Transport; cross-surface job lock (REST start blocks MCP start) [SC-007] [W-AGENT-2/6]
  Done when: a parity test table passes for every capability; concurrent REST+MCP start yields exactly one running job.

## Phase 6 — Web UI (User Story 3, P2) — Preact

- [ ] **T050** UI shell: Preact + Vite app, nav (Projects, Jog/Align, disabled "Camera Calibration (coming soon)"), global machine-status pill from WS, REST+WS client [FR-030/031] [UI_FLOW.md]
  Done when: app boots, nav renders, status pill reflects WS state (connecting→idle), CSS applied (CC-2); served by the Fastify server in build mode (W-SYS-1).
- [ ] **T051** [P] Projects screen: list, upload (multipart, validated), delete (with confirm) [FR-031/033] [W-MAKER-1/9]
  Done when: lists projects; valid upload adds a card; invalid upload shows the field error and adds nothing; delete confirms then removes; matches api.md field names.
- [ ] **T052** [P] Project Detail screen: interactive toolpath preview + report (bbox/size/time), editable per-op settings (power 0–100, speed>0, passes≥1) + placement (within bed), save (`PUT`) [FR-016/032] [W-MAKER-2/3]
  Done when: preview + report render; edits validate inline with the exact messages in UI_FLOW.md; save persists and re-render reflects changes.
- [ ] **T053** [P] Jog/Align screen: jog X/Y/Z, home, go-to-center, unlock; live position + state from WS; soft-limit feedback [FR-026/027] [W-MAKER-4]
  Done when: each control hits the right endpoint; live MPos updates from WS; jog past bed shows clamp; no laser fire.
- [ ] **T054** Run panel: dry-run, frame (confirm), start (confirm), pause/resume, stop (confirm), live progressbar; nothing auto-fires [FR-024/025/033] [W-MAKER-5/6/7/8]
  Done when: each action gated by `role="alertdialog"` where destructive (CC-4); progressbar advances from WS; pause/resume/stop reflect state; second start shows 409.
- [ ] **T055** Loading/initialization states across async screens (Projects: load/empty/error; Detail: render pending/error; Jog/Run: connecting/disconnected) — never show "ready" mid-init [plan loading states]
  Done when: each named screen shows an intermediate state for >1s ops and an actionable error on failure; transitions tested.

## Phase 7 — Integration hardening (gates E2E)

- [ ] **T060** Harden engine/loader integration tests — determinism + validation subdomain [FR-010/011/004/005]
  Done when: runs green against the real engine + loader; no skip guards; no vacuous assertions; happy + error paths for every public function; golden SHAs asserted.
- [ ] **T061** Harden jobcontrol/transport integration tests — streaming + safety subdomain [FR-021/022/025] (non-`[P]`: shares the fake Transport fixture)
  Done when: green; abort-on-error, job lock, pause/resume/stop, persistence all asserted via the real core; no skips.
- [ ] **T062** Harden server + MCP integration tests — API + parity subdomain [FR-040/041/042] (non-`[P]`: shares ports)
  Done when: green; every endpoint + tool exercised; MCP↔REST parity asserted; cross-surface lock asserted.
- [ ] **T063** Flow mirror tests (API-level) mirroring the Maker E2E flows: upload→preview→edit→dry-run→frame→run→complete via HTTP+WS against the fake Transport [mirrors W-MAKER-1/2/3/5/6/7]
  Done when: each multi-step flow walks via HTTP/WS and asserts final state; green with zero skips.
- [ ] **T064** Phase 7 validation
  Done when: `pnpm test` (unit+golden+integration) exits 0 with 0 failures AND 0 skips; every FR in Phases 3–6 has ≥1 test driving the real path; runner-verified.

## Phase 8 — E2E (mcp-browser; one task per workflow)

- [ ] **T070** Add `nix-mcp-debugkit` flake input; expose `packages.mcp-browser` + config writer pinning the MCP command to its Nix store path [plan E2E]
  Done when: `nix run .#mcp-browser` resolves from `flake.lock`; config written to `mcp/browser.json`.
- [ ] **T071** Register mcp-browser + permissions in `.claude/settings.json` (allow `nix run .#mcp-browser`, headless Chromium) [plan E2E]
  Done when: the runner can launch mcp-browser without mid-run permission prompts.
- [ ] **T072** `test/e2e/setup.sh` + `teardown.sh`: build + boot the server with the **fake-machine** profile, seed the sample projects, write `$STATE_DIR/env`, idempotent; kill orphans on known ports [plan E2E]
  Done when: setup brings up a hardware-free server + UI and writes connection info; teardown cleans up; both idempotent.
- [ ] **T073** Declare `test:e2e` in every package.json hosting E2E specs so the verify gate runs them [plan E2E]
  Done when: `pnpm test:e2e` discovers and runs the workflow specs; audited present.
- [ ] **T074** [P] Playwright scripted regression harness scaffolding (selectors by role/accessible name per workflows.md) [plan E2E]
  Done when: a smoke spec drives the booted UI by role/name; CC-1/CC-2/CC-3 helpers exist.

> One E2E task per workflow. Single runtime (one browser) → **not** `[P]` among themselves. Each
> references its workflow in workflows.md; do not duplicate steps. `[needs: mcp-browser, e2e-loop]`.

- [ ] **T075** E2E W-DEV-1 (cold `pnpm dev` working page) [needs: mcp-browser, e2e-loop]
- [ ] **T076** E2E W-SYS-1 (build + start serves same UI) [needs: mcp-browser, e2e-loop]
- [ ] **T077** E2E W-SYS-4 (shutdown aborts in-flight job) [SC-009] [needs: mcp-browser, e2e-loop]
- [ ] **T078** E2E W-MAKER-1 (upload valid + 4 invalid edges) [SC-002] [needs: mcp-browser, e2e-loop]
- [ ] **T079** E2E W-MAKER-2 (preview + deterministic report) [SC-001] [needs: mcp-browser, e2e-loop]
- [ ] **T080** E2E W-MAKER-3 (edit settings + placement + validation) [needs: mcp-browser, e2e-loop]
- [ ] **T081** E2E W-MAKER-4 (jog/home/center + clamp + live status) [SC-004] [needs: mcp-browser, e2e-loop]
- [ ] **T082** E2E W-MAKER-5 (dry-run, no motion) [needs: mcp-browser, e2e-loop]
- [ ] **T083** E2E W-MAKER-6 (frame at safe power, confirm) [needs: mcp-browser, e2e-loop]
- [ ] **T084** E2E W-MAKER-7 (run + progress + pause/resume/stop + abort edges) [SC-003] [needs: mcp-browser, e2e-loop]
- [ ] **T085** E2E W-MAKER-8 (concurrent start rejected) [SC-005] [needs: mcp-browser, e2e-loop]
- [ ] **T086** E2E W-MAKER-9 (delete with confirm) [needs: mcp-browser, e2e-loop]
- [ ] **T087** E2E coverage sweep vs UI_FLOW.md flowchart — every nav edge exercised [SC-006] [needs: mcp-browser, e2e-loop]

> Agent E2E (W-AGENT-1..6) are covered at integration tier (T044, T062, T063, W-AGENT-2/4/6) since
> MCP has no browser surface — recorded here so no workflow is silently uncovered.

- [ ] **T088** Wire E2E into `pre-pr` with timeout + retry wrapper [plan pre-PR]
  Done when: `pnpm pre-pr` includes e2e with a bounded timeout + single retry on flake.

## Phase 9 — Smoke, README, CI, validation

- [ ] **T090** Local smoke (no hardware): build, boot with fake profile, walk every primary user flow + run each MCP tool, diff MCP vs REST; cold-start + warm-start [plan post-impl]
  Done when: all primary flows pass against the built artifact; cold-start first-run works; fix-validate loop (20-cap).
- [ ] **T091** Generate `README.md` (public preset): tagline, badges, description, getting started (`nix develop`, `pnpm dev`), config table (machine profile, transport), project-format overview + link to `project.schema.json`, safety notes (single-client, frame/dry-run, soft-limits), security notes (untrusted uploads), license [plan README]
  Done when: every command in the README runs as written; sections present; MIT LICENSE added.
- [ ] **T092** [needs: gh, ci-loop] CI/CD validation: push branch, iterate until CI green (incl. security scans), open PR [SC-008]
  Done when: CI green on all jobs; SARIF uploaded; PR created from the feature branch to main.
- [ ] **T093** [needs: gh] Observable output validation: README badges resolve, CI artifacts downloadable, default-branch readiness, automatable acceptance scenarios exercised [plan]
  Done when: badge checks 200/valid SVG; artifacts present; fix-validate loop (10-cap).
- [ ] **T094** REVIEW: final code review of the branch diff (runner-appended)
  Done when: review clean or findings addressed.

---

## Phase Dependencies

```
P1 Setup ─┬─> P2 Foundational ─┬─> P3 Engine (US1) ───┐
          │                    │                       ├─> P5 Server+MCP ─> P6 UI ─> P7 Harden ─> P8 E2E ─> P9 Smoke/CI
          └────────────────────┴─> P4 Transport+JobCtl ┘
```
- **P3 (engine)** and **P4 (transport/jobcontrol)** both depend only on P1+P2 → can proceed in
  parallel workstreams; they converge at **P5** (server/MCP consume both).
- Within P3, emitters **T023–T026** are `[P]`; within P6, screens **T051–T054** are `[P]`.
- **P8 E2E** depends on **P7** being green (integration hardening gates the expensive browser crawl).
- **P9** CI loop (T092) is its own phase after smoke (avoids circular phase deps).

## E2E / coverage gap check (single-runtime web project)

Walked spec edge cases + workflows against tasks: upload validation (T078), out-of-bounds (T081),
abort-on-error (T084), single job lock (T085), shutdown safety (T077), MCP parity + cross-surface
lock (T044/T062). Agent-persona workflows covered at integration tier (no browser surface). No
Android/iOS/desktop runtime → only mcp-browser. No payments/auth/webhooks → those categories N/A.
No category left silently uncovered.
