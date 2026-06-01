# etchspec Constitution

etchspec turns a **declarative, code-first project** into a deterministic laser
job (G-code) for a GRBL-based engraver, with an authoring/preview web UI and an
MCP surface that mirrors every user-facing capability. The name says it: a
project is an **etch spec** — edit the spec, get the same result every time.

## Core Principles

### I. Determinism & Reproducibility (NON-NEGOTIABLE)
A project is the single source of truth: given the same project bundle and the
same etchspec version, rendering MUST produce byte-identical G-code and an
equivalent preview. No hidden state, no clocks, no randomness, no
network-dependent inputs in the render path. Project bundles are diffable and
versioned in git. Repeatable builds — re-running a project tomorrow, or
generating it from another repo (e.g. OpenSCAD-driven box/fixture generators) —
is the whole point.

### II. Project-as-Data, Engine-as-Function
The **project format** (a folder/bundle: assets in raster + SVG, per-operation
settings for cut/engrave/trace/etc., and a layout that places assets on the
bed) is a stable, documented, versioned schema — the core contract. The
**engine** is a pure function `render(project) → { gcode, preview, report }`
with no side effects. Everything else (web UI, MCP, transport) orchestrates
around that function. Schema changes are versioned and migratable.

### III. One Language, Shared Types (TypeScript)
Engine, web UI, and MCP servers are TypeScript in a single monorepo
(pnpm workspaces). The project-format types, operation settings, and G-code
contract are defined once in a shared package and imported everywhere — never
duplicated across a process boundary. This keeps the UI, the agent surface, and
the renderer provably in sync.

### IV. MCP Parity — "if a user can do it, an agent can too"
Every capability exposed to a human through the web UI MUST also be exposed
through an MCP server: list/create/edit/validate projects, render/preview,
list assets, start/monitor/stop/jog a job, query machine status. The web UI and
the MCP servers are both thin clients over the same engine + job-control core;
neither gets a capability the other lacks. New user features ship with their MCP
tool in the same change.

### V. Transport Abstraction (deployment-agnostic)
The laser is reached through a **Transport** interface with at least two
implementations: a raw TCP socket (the WiFi bridge, e.g. `host:8080`) and USB
serial (GRBL over a tty). The engine and job-control core know nothing about
*where* etchspec runs or *how* the laser is wired — that is pure configuration.
etchspec is an ordinary app; the host it eventually runs on is out of scope for
its design.

### VI. Safety by Construction
This software fires a 48W laser. Therefore: streaming uses the GRBL
character-counting protocol and aborts (feed-hold + `M5`) on any `error:` /
`ALARM:`; the control connection is single-client and is always released when
idle; jobs can be **dry-run** (validate + bbox/time, no motion) and **framed**
(trace the bounding box at safe/low power before burning); all bed coordinates
are soft-limit clamped to the configured work area; nothing auto-fires without
an explicit, separable start step. Safety paths are tested, not assumed.

### VII. Test-First, Real Behavior (NON-NEGOTIABLE)
Per the **public** quality preset: enterprise-grade test infrastructure, CI/CD,
and structured logging. Determinism is enforced by golden-file tests (project →
exact G-code). Integration tests exercise the real engine, a fake/loopback
Transport, and the MCP servers over their real protocol — not mocks of our own
code. Every feature lands with tests; the render path has golden coverage.

## Additional Constraints (Technology & Security)

- **Stack**: TypeScript everywhere; pnpm monorepo. Web UI framework chosen in
  the plan phase. Image work (raster → engrave scan) and SVG path handling in
  TS. G-code streaming via a serial/TCP transport.
- **Nix-first**: all tooling lives in the project `flake.nix` devShell. No
  global installs. `direnv`/`nix develop` is the entry point.
- **Security (public preset)**: it serves a web UI and accepts uploaded project
  bundles + assets. Treat all uploads as untrusted — validate/sanitize asset
  types and the project schema, constrain file sizes and paths (no zip-slip /
  path traversal), and never execute uploaded content. Security headers on the
  web server; secrets via env, never committed. No multi-user auth and no heavy
  observability stack are in scope (single-user, network-exposed).
- **code-review-graph** is a first-class dependency, wired into the devShell and
  kept fresh; agents query it before adding code.

## Development Workflow

- SDD order: constitution → specify → clarify → analyze (loop until clean) →
  plan → workflows → tasks → implement. Specs are the primary artifact.
- Each phase produces files under `specs/`; the engine contract and project
  schema are written down before implementation.
- Per-phase code review; fix-validate loops after every phase; CI must be green
  (including golden/determinism tests) before merge.
- The reference Python prototype under `reference/python-prototype/`
  (`laser_common.py`: GRBL TCP client, character-counting streamer, G-code
  parser; `laser_preview.py`: toolpath rendering) is **porting reference only**
  — the shipped engine is TypeScript and is the source of truth.

## Governance

This constitution supersedes other practices. Amendments require updating this
file with a version bump and a short rationale. Any deviation (especially from
Determinism, MCP Parity, or Safety) must be justified in the plan and reviewed.
Complexity must earn its place — start simple, prefer the smallest design that
satisfies the principles.

**Version**: 1.0.0 | **Ratified**: 2026-06-01 | **Last Amended**: 2026-06-01
