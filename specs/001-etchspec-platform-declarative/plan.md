# Implementation Plan: etchspec platform

**Branch**: `001-etchspec-platform-declarative` | **Date**: 2026-06-01
**Spec**: [spec.md](./spec.md) | **Constitution**: [v1.0.0](../../.specify/memory/constitution.md)

## Summary

A TypeScript pnpm monorepo that renders a **declarative project** (folder + `project.json`,
ordered `operations[]`, raster + SVG assets) into **deterministic G-code** + a preview, and
runs it on a GRBL engraver through a **Transport** abstraction. A lightweight Preact UI and
**two MCP servers** (authoring, machine-control) are thin clients over one engine + one
job-control core. Determinism, MCP parity, transport abstraction, and laser safety are the
load-bearing constraints. Design detail lives in [research.md](./research.md),
[data-model.md](./data-model.md), [contracts/](./contracts/), and [UI_FLOW.md](./UI_FLOW.md).

## Technical Context

**Language/Version**: TypeScript 5.x on Node 22 (ESM)
**Primary Dependencies**: Fastify + @fastify/websocket (server), Preact + Vite (UI),
Zod (schemas → TS types → JSON Schema → MCP input schemas, one source of truth),
better-sqlite3 (job history), serialport (USB) + node:net (TCP) transports,
pngjs / pinned jpeg decoder (deterministic raster decode — **not** sharp), svgson +
path parser + fixed-tolerance flattener (SVG), smol-toml (config), Pino (logs),
@modelcontextprotocol/sdk (MCP), Vitest (tests)
**Storage**: filesystem for project folders; SQLite (better-sqlite3) for job run history
**Testing**: Vitest (unit/integration), golden-file determinism tests, mcp-browser E2E
**Target Platform**: Node service + browser UI on a trusted LAN (host is out of scope by design)
**Project Type**: web application (monorepo: shared lib + engine + server + UI + 2 MCP servers)
**Performance Goals**: render a typical project < 2 s; stream without starving GRBL's RX
buffer (char-counting); status poll ~4 Hz
**Constraints**: render path is pure + **byte-identical** (no clock/rng/network); single-client
control connection; soft-limit clamped to bed (400×392 reference)
**Scale/Scope**: single user; tens of projects; ~16 REST endpoints + WS; ~15 MCP tools

## Constitution Check

*GATE: re-checked after Phase-1 design. All pass — no Complexity Tracking rows needed.*

| Principle | How the plan satisfies it |
|-----------|---------------------------|
| I. Determinism | Pure `render(LoadedProject)`; all I/O/decoding in the loader; fixed float formatting + canonical word order + content-hash header (no clock); golden-SHA tests (SC-001). Pure-JS image decode avoids libvips nondeterminism. |
| II. Project-as-data / engine-as-function | `@etchspec/types` Zod schema is the project contract; engine is a side-effect-free function returning `{gcode,preview,report}`. |
| III. One language, shared types | All packages TS; `@etchspec/types` imported by engine, server, UI, both MCP servers — no duplicated contract. |
| IV. MCP parity | Every REST capability has a 1:1 MCP tool ([mcp-tools.md](./contracts/mcp-tools.md)); UI + MCP both call the same core (IC-004). SC-007 enforces parity. |
| V. Transport abstraction | `Transport` interface (IC-002) with TCP + serial + fake impls; core is transport-agnostic; host out of scope. |
| VI. Safety by construction | Char-counting stream, abort (feed-hold + `M5`) on error/ALARM, single-client release, dry-run + frame, soft-limit clamp, explicit start, single job lock. SC-003/004/005/009. |
| VII. Test-first / real behavior | Golden determinism, integration over real engine + fake Transport + real MCP protocol, mcp-browser E2E for every UI_FLOW. |

## Project Structure

### Documentation (this feature)
```
specs/001-etchspec-platform-declarative/
├── plan.md            # this file
├── research.md        # 16 decisions w/ rationale + rejected alternatives
├── data-model.md      # entities, SQLite schema, Job state machine
├── UI_FLOW.md         # screens, nav, state machines, validation
├── workflows.md       # Phase 5.5 — persona E2E test contract (next)
├── tasks.md           # Phase 6 (next)
└── contracts/
    ├── project.schema.json     # published JSON Schema for project.json (authoritative)
    ├── api.md                  # REST + WS
    ├── mcp-tools.md            # two MCP servers' tools
    └── interface-contracts.md  # IC-001.. internal contracts
```

### Source code (monorepo)
```
etchspec/
├── flake.nix / flake.lock        # devShell (node22, pnpm, vitest, playwright deps, crg)
├── pnpm-workspace.yaml
├── package.json                   # root scripts (dev/build/test/test:golden/test:e2e/lint/typecheck/pre-pr)
├── tsconfig.base.json
├── packages/
│   ├── types/                     # @etchspec/types — Zod schemas → TS types, JSON Schema, MCP input schemas (source of truth)
│   ├── engine/                    # @etchspec/engine — pure render(LoadedProject)→{gcode,preview,report}; per-op emitters; gcode formatter; preview SVG/PNG
│   ├── project/                   # @etchspec/project — loader (folder→LoadedProject: decode raster, flatten SVG, validate); untrusted-upload guard
│   ├── transport/                 # @etchspec/transport — Transport iface + TCP + serial + fake (ports reference/python-prototype)
│   ├── jobcontrol/                # @etchspec/jobcontrol — char-counting streamer, job lock, lifecycle, status poll, abort; SQLite history
│   └── config/                    # @etchspec/config — TOML 3-layer, machine profile, fail-fast
├── apps/
│   ├── server/                    # Fastify REST + WS; serves built UI; health; graceful shutdown
│   └── web/                       # Preact + Vite UI (Projects, Detail/Preview, Jog, Run)
├── mcp/
│   ├── authoring/                 # MCP server: projects/render/preview (no hardware)
│   └── machine/                   # MCP server: job/jog/status (Transport); runnable standalone
├── samples/                       # sample projects (coaster, box) — golden fixtures
├── test/
│   ├── golden/                    # project → committed gcode SHA
│   ├── integration/               # engine + fake transport + real MCP protocol
│   └── e2e/                       # mcp-browser flows (+ setup.sh/teardown.sh: server w/ fake transport)
└── reference/python-prototype/    # porting reference only
```

**Structure Decision**: monorepo with a thin **shared-types** core and a **library-first**
split — engine/project/transport/jobcontrol/config are pure libraries; server, web, and the two
MCP servers are thin adapters. This makes MCP parity and "two clients, one core" structural
rather than aspirational, and keeps the determinism-critical surface (engine + loader) isolated
and independently testable.

## Runtime State Machines

- **Job lifecycle** (in `jobcontrol`): `queued → running → (paused ⇄ running) → {completed|failed|stopped}`.
  Triggers: start/pause/resume/stop, `ok` acks, `error:`/`ALARM:`, transport drop. Actions on
  failure/stop: feed-hold + `M5` + release. Full diagram in [data-model.md](./data-model.md).
- **Transport connection**: `closed → connecting → open(single-client) → closed`; `error:`/`ALARM:`/
  disconnect → abort path. Never `0x18` on connect; `$X` to clear alarms (IC-002).
- **UI machine-status + run panel**: in [UI_FLOW.md](./UI_FLOW.md).

## Interface Contracts (internal)

Defined in [contracts/interface-contracts.md](./contracts/interface-contracts.md): IC-001 shared
types (Zod source of truth), IC-002 Transport, IC-003 engine render signature/output, IC-004
job-control core (single lock, shared by server + machine MCP), IC-005 project-loader output,
IC-006 SQLite history schema, IC-007 project.json field names. Tasks tag `[produces/consumes: IC-xxx]`.

## Testing Strategy

**Tiers**: unit (schema, emitters, char-counting math, status parser, clamp, bbox/time) →
golden/determinism (sample project → committed gcode SHA; re-render identical) → integration
(real engine + **fake Transport** + **real MCP protocol** over stdio; full job lifecycle, abort,
job lock, SQLite persistence) → E2E (**mcp-browser** headless Chromium, every UI_FLOW flow against
a fake-transport server). Coverage via Vitest c8, wired into the default test command.

**Test plan matrix (SC → test shape):**

| SC | Tier | Fixtures | Assertion |
|----|------|----------|-----------|
| SC-001 | golden | `samples/coaster`,`samples/box` | gcode SHA matches committed golden; 2× render identical |
| SC-002 | unit + integration | bad-schema / missing-asset / zip-slip / bad-MIME / oversize bundles | each rejected with precise field error; no partial import |
| SC-003 | integration | fake Transport scripted `ok`/`error:`/`ALARM:` | char-counting respected; abort → feed-hold + `M5`; progress events correct |
| SC-004 | unit + integration | out-of-bounds geometry; jog past bed | render errors; jog/center clamped |
| SC-005 | integration | concurrent start via server + machine MCP | exactly one running, one `job_already_running` |
| SC-006 | E2E | fake-transport server + sample projects | every UI_FLOW flow passes (mcp-browser) |
| SC-007 | integration | same fake Transport | each MCP tool result == equivalent REST result |
| SC-008 | CI | — | Tier-1 scan: 0 critical vulns, 0 secrets |
| SC-009 | integration | in-flight job + SIGTERM | shutdown aborts (feed-hold + `M5`), releases transport ≤ timeout |

**Fix-validate loop**: after each phase, run the phase's tests; failures feed back to the
implementing agent until green. Vitest structured (JSON) reporter for agent-readable output.

**Adversarial/security**: upload guard tests (traversal, MIME, size, non-image, executable
content never run); `project.json` is data only (no eval). Untrusted XML parse for SVG (no entity
expansion / external refs). Tier-1 CI scanning (dep audit + gitleaks + SAST).

## Phase Plan & Dependencies

- **Phase 0 — Research** ✅ ([research.md](./research.md), contracts, data-model, UI_FLOW).
- **Phase 1 — Setup & Test Infra**: pnpm workspace + tsconfig + flake devShell task; `@etchspec/types`
  (Zod → TS + exported JSON Schema, golden-matched to `project.schema.json`); Vitest + reporter +
  fixtures + sample projects; CI skeleton. *(blocks everything)*
- **Phase 2 — Foundational Infra**: config (TOML 3-layer + machine profile), Pino logging + correlation
  IDs, typed error hierarchy + HTTP mapping, SQLite migrations + history store, graceful-shutdown
  scaffold, health endpoints, GitHub Actions (lint/typecheck/unit/golden/integration/e2e/security).
- **Phase 3 — Engine (US1, P1)**: project loader (decode/flatten/validate, upload guard); gcode
  formatter (determinism); four op emitters (engrave-raster, cut, trace, engrave-vector-fill);
  preview render; report (bbox/size/time). *Golden tests gate this phase.* **First user-visible result.**
- **Phase 4 — Transport + Job control (US2, P1)**: Transport iface + fake (first), then TCP + serial;
  char-counting streamer; job lock + lifecycle; dry-run + frame; status poll; abort paths; persist
  to SQLite. *Integration over fake Transport gates this phase.*
- **Phase 5 — Server + MCP (US4 + API)**: Fastify REST + WS over the core; authoring MCP server;
  machine MCP server (standalone-capable). MCP-parity integration tests gate this phase.
- **Phase 6 — Web UI (US3, P2)**: Preact Projects / Detail+Preview / Jog / Run; WS live status;
  confirmations. UI_FLOW screens.
- **Phase 7 — E2E + hardening**: mcp-browser flows for every UI_FLOW; shutdown/abort E2E; security
  scan green; docs/README + RUNBOOK.

**Parallelization**: within Phase 1 the packages scaffold in parallel after `types`; engine op
emitters (Phase 3) are mutually independent `[P]`; UI screens (Phase 6) are independent `[P]`.
Transport impls (Phase 4) parallel after the fake + interface land.

## Critical Path (walking skeleton)

`load sample project → render → preview + report` (Phase 3) → `stream over fake Transport with
dry-run/frame/abort` (Phase 4) → `REST/MCP start + WS status` (Phase 5) → `UI: pick project →
preview → run → watch progress` (Phase 6). First "it works" moment = end of Phase 3 (deterministic
gcode + preview from a real sample). First end-to-end run = end of Phase 5 (against fake Transport);
first real-laser run is a manual, framed, low-power smoke test post-Phase-7.

## Pre-PR Gate

`pnpm pre-pr` = typecheck + lint + unit + golden + integration + security scan (+ e2e on the full
gate). Must be green before merge; agents read CI via `gh` and auto-push fixes until green.

## Post-implementation Validation

Build: `pnpm build`. Smoke (no hardware): boot server with the **fake-machine** profile, load a
sample project in the UI, render+preview, dry-run+frame+start, watch WS progress to completion;
run each MCP tool and diff against REST. Real-laser smoke is manual: `machine.status` → `center` →
`dry-run` → `frame` → low-power burn on scrap, user present.

## Complexity Tracking

None — no constitution violations; no abstraction beyond the library-first split, which the
two-clients-one-core (MCP parity) and determinism-isolation requirements directly justify.
