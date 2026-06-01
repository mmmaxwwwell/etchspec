# Research: etchspec platform

**Feature**: `001-etchspec-platform-declarative`
**Phase**: 0 (research / technology decisions)
**Status**: Settled — decisions below are the inputs to plan/tasks.

This document records every major technology decision, each tied to a
constitutional principle and/or a functional requirement. Format per decision:
**Decision** / **Rationale** / **Alternatives rejected**. Determinism-critical
choices (float formatting, image decode) are called out explicitly with their
residual risk, because Principle I (Determinism & Reproducibility) is
NON-NEGOTIABLE.

A note on scope: several of these were **settled in the pre-interview
conversation** and are recorded here as confirmed rather than re-litigated (see
`interview-notes.md`). User pushbacks that shaped them are noted inline.

---

## 1. Monorepo tool — pnpm workspaces

**Decision**: pnpm workspaces (a single repo with `packages/*` and `apps/*`),
pnpm as the package manager, with a root `pnpm-workspace.yaml`.

**Rationale**: Principle III mandates one language and **shared types defined
once** across engine, UI, and both MCP servers. A workspace lets the
`@etchspec/types` package be imported by every other package with no
publish/version dance, and pnpm's content-addressed store + strict
`node_modules` (no phantom deps) keeps the dependency graph honest — which
matters because the determinism guarantee must not silently pull in a
transitive package that affects render output. pnpm is the lightest of the
mainstream choices and is reproducible under Nix (it pins via
`pnpm-lock.yaml`).

**Alternatives rejected**:
- **npm/yarn workspaces** — npm's flat hoisting allows phantom dependencies
  (a package importing something it never declared), which undermines the
  "no hidden inputs in the render path" guarantee. yarn (berry) PnP adds a
  resolution layer that fights Nix and the bundlers.
- **Nx / Turborepo** — task-graph orchestrators add a build-cache + config
  surface we do not need at this size; the constitution says "complexity must
  earn its place." pnpm's own `--filter` and `pnpm -r` cover our task running.
  (Turborepo can be added later purely as a CI cache without changing the
  package layout.)

---

## 2. Web UI framework — Preact + Vite

**Decision**: Preact (via `preact` + `@preact/preset-vite`) bundled with Vite.

**Rationale**: The UI is intentionally small (FR-031: project list, preview,
jogger, run panel — and explicitly **not** an editor, FR-032). Preact gives a
React-compatible component model at ~3 KB runtime with far fewer transitive
dependencies, which is the **user pushback recorded in interview-notes**
("Preact + Vite — lightweight, fewer deps"). Vite gives fast HMR, a trivial dev
server that proxies to Fastify, and a deterministic production build.

**Alternatives rejected**:
- **React** — heavier, more transitive deps, no feature we need that Preact
  lacks at this scale. Rejected on the explicit "fewer deps" pushback.
- **Svelte / Solid / Vue** — fine frameworks, but they pull the team off the
  React mental model the rest of the agent ecosystem (and the `code-review-react`
  skill) assumes; no offsetting benefit for four screens.
- **htmx / no-framework** — the jogger + live-status + run panel are genuinely
  stateful (WebSocket-driven progress, optimistic disable of hardware buttons);
  a component framework pays for itself here.

---

## 3. HTTP/WS server — Fastify

**Decision**: Fastify for the REST API and the WebSocket endpoint
(`@fastify/websocket`), plus `@fastify/multipart`, `@fastify/helmet`,
`@fastify/cors`, `@fastify/static`.

**Rationale**: Fastify has first-class JSON-Schema validation on routes
(directly serves FR-004's field-level validation and FR-051's typed-error
boundary), a mature plugin ecosystem covering every cross-cutting requirement
(multipart uploads FR-005, security headers FR-053, CORS FR-053, static UI),
native Pino integration (FR-050), and graceful-shutdown hooks (FR-054). It is
fast and low-overhead, matching the single-user/trusted-LAN scale.

**Alternatives rejected**:
- **Express** — no built-in schema validation or first-class Pino; the
  ecosystem is older/callback-shaped; we'd reassemble what Fastify ships.
- **Hono / tRPC** — Hono is lean but its WS story and multipart story are
  thinner; tRPC couples client and server type-magic in a way that fights MCP
  parity (the MCP servers are *separate* clients of the same core, not tRPC
  consumers). We want a plain, documented REST wire contract (see `api.md`) so
  the MCP tools and the UI can both target it identically.

---

## 4. Render purity approach — pure function, no ambient I/O

**Decision**: The engine package `@etchspec/engine` exposes
`render(project: LoadedProject) → { gcode: string, preview: PreviewImage, report: Report }`
as a **pure, synchronous** function. It receives an already-loaded project
(asset bytes decoded into in-memory raster/vector models by the *loader*, not
the engine) and performs no file, clock, network, or RNG access. All inputs that
could vary (units, bed, the etchspec engine version string baked into the gcode
header) are passed in explicitly.

**Rationale**: Principle II (Engine-as-Function) and Principle I (Determinism).
Pushing all I/O — file reads, image *decoding*, SVG *parsing* — to the loader
boundary means the determinism-critical surface is small, testable, and
golden-fileable (SC-001, FR-010, FR-011). Synchronous keeps ordering trivially
deterministic (no promise-scheduling nondeterminism in the hot path).

**Alternatives rejected**:
- **Async render returning a stream** — introduces scheduling order and
  back-pressure as variables; unnecessary at our output sizes (a job is
  kilobytes-to-megabytes of text, comfortably in-memory).
- **Engine reads the project folder itself** — would put `fs` and image/SVG
  decoding (both platform-sensitive) inside the purity boundary; rejected so the
  decode-determinism risk (§7) is isolated in one auditable place.

**Float-formatting rule (determinism-critical, see also §8)**: the engine MUST
format every coordinate/feed/power number through one shared helper
`fmtNum(n, decimals)` that (a) rounds half-away-from-zero at a fixed decimal
count per field-class (X/Y/Z and I/J: **3** decimals = micron resolution; F
feed: **0**; S power: **0**), (b) emits a leading `0` for values in (-1,1)
(`0.500`, `-0.250`), (c) strips a negative sign from a rounded zero
(`-0.000` → `0.000`), and (d) never uses exponential notation. `Number.toFixed`
is **not** used directly because its rounding is implementation-influenced for
certain values and it can emit `-0`. This rule is what makes byte-identical
output achievable across machines/Node versions.

---

## 5. Transport abstraction — `node:net` (TCP) + `serialport` (USB) + fake

**Decision**: A `Transport` interface (defined in `@etchspec/types`, contract
IC-001) with three implementations in `@etchspec/transport`:
- **TcpTransport** over the Node built-in `node:net` socket (the A40 Pro V2 WiFi
  bridge speaks raw GRBL on `host:8080`).
- **SerialTransport** over the `serialport` npm package (GRBL over a tty).
- **FakeTransport** — an in-process GRBL emulator that produces `ok` / `error:` /
  `ALARM:` / `<...>` status, for tests (FR-020, SC-003).

**Rationale**: Principle V (Transport Abstraction). TCP needs no dependency —
`node:net` is in core and is the most determinism- and audit-friendly choice for
the primary (WiFi-bridge) path, which is exactly what the Python reference uses
(`socket.create_connection`). `serialport` is the de-facto, well-maintained Node
serial library with prebuilt N-API binaries across platforms; it is the only
realistic way to talk to a GRBL tty from Node. The fake impl is mandated by the
constitution's "real engine + fake/loopback Transport" testing rule (Principle
VII) and lets the entire job lifecycle + MCP servers be tested with no hardware.

The interface deliberately mirrors the reference `GrblClient`: line send +
read-until-`ok`/`error`, a realtime-byte channel (`?` `!` `~` `0x18`-never /
`0x85`), a status read, single-client connect, and close. **Critical porting
constraint preserved from the reference**: never send `0x18` (Ctrl-X) on
connect — the bridge drops the socket — use `$X` to clear alarms (FR-023, the
reference's hardware note at `laser_common.py:14`).

**Alternatives rejected**:
- **A serial *and* TCP wrapper library** (e.g. some unified "gcode-sender")
  — couples us to someone else's protocol opinions and obscures the
  char-counting + abort-on-error logic we must own and test (FR-021/FR-022).
- **WebSerial / browser transport** — the browser is a client of the server,
  not the laser owner; the server (or the standalone machine MCP) owns the
  single-client connection. Out of scope.
- **`node-serialport` alternatives (`@node-rs/*`, raw `tty`)** — less mature,
  fewer prebuilt binaries; `serialport` is the safe choice and Nix can supply
  its build toolchain in the devShell if a rebuild is ever needed.

---

## 6. SVG parsing — `svgson` + `svg-path-parser` + a small flattener

**Decision**: Parse SVG XML with **`svgson`** (XML → plain JS object tree, no
DOM), extract path geometry with **`svg-path-parser`** (or `svgpath` for
transform normalization), and flatten curves to polylines with our **own**
deterministic adaptive subdivision (fixed tolerance, fixed max-depth). Only a
documented SVG subset is supported in v1 (paths, basic shapes, transforms,
groups; no CSS, no scripts, no external refs).

**Rationale**: FR-001/FR-012 require SVG assets for cut/trace/vector-fill.
Determinism (Principle I) forbids handing geometry to a renderer whose curve
tessellation we can't pin. Owning the flattener (fixed tolerance → fixed segment
count) is what makes vector output byte-identical. `svgson` is dependency-light
and does not require a browser DOM. Treating SVG as untrusted XML with **no
script/entity/external-ref expansion** also satisfies FR-005 (never execute
uploaded content) — relevant because SVG can carry `<script>` and XXE vectors.

**Alternatives rejected**:
- **`@svgdotjs/svg.js` / `jsdom` + browser SVG APIs** — pull a DOM and
  browser-geometry code whose tessellation is not under our control and not
  guaranteed stable; heavier and an XXE/script risk surface.
- **`paper.js` / `opentype`-style full vector engines** — far more than we need;
  their boolean/curve math is a determinism black box.
- **Resvg / librsvg (native)** — same cross-platform bit-stability risk as
  libvips (see §7); rejected for any path that feeds gcode.

---

## 7. Raster image decode — pure-JS decoders (`pngjs` / a pinned JPEG decoder), NOT sharp

**Decision (determinism-critical)**: Decode raster assets with **pure-JavaScript
decoders** — `pngjs` for PNG and `jpeg-js` for JPEG — to obtain a deterministic
RGBA pixel buffer, then do grayscale conversion, optional resampling, and
dithering/threshold in **our own** fixed-point TypeScript code. **`sharp`
(libvips) is explicitly NOT used in the render path.**

**Rationale (the core risk)**: Principle I demands **byte-identical** gcode
(FR-011, SC-001). For `engrave-raster`, the pixel values *are* the program — S
(power) per pixel comes straight from decoded darkness (FR-012). `sharp` wraps
libvips, a native library whose exact output can vary across libvips versions,
SIMD paths, build flags, and platforms (and whose JPEG/PNG decode delegates to
system libjpeg-turbo/libpng, again version-sensitive). That is an unacceptable
input to a byte-identical guarantee: a CI runner and a developer's machine could
produce different gcode for the same project. Pure-JS decoders run the *same*
algorithm everywhere on any Node version, so the decoded buffer — and therefore
the gcode — is stable. We also own resampling and dithering so those steps add
no hidden platform variance.

**Residual risk + mitigation (documented, per the task)**:
- **JPEG is inherently lossy/ambiguous.** Decoders may differ in IDCT rounding
  and chroma upsampling. Mitigation: (a) we pin the decoder version in
  `pnpm-lock.yaml`; (b) golden tests render sample raster projects and assert
  the gcode SHA, which would catch any decoder drift on upgrade; (c) we
  **recommend PNG for engrave assets** in the docs and normalize JPEG to a
  grayscale buffer immediately on load. If even pinned JPEG decode proves
  unstable, the fallback is to **pre-bake** raster assets to PNG at upload time
  (still pure-JS) so the stored project is already in the deterministic format.
- **Performance**: pure-JS decode/resample is slower than libvips. Acceptable —
  this is a single-user authoring tool, not a thumbnail farm, and decode happens
  once at load, outside the hot golden-tested path.

**Preview rendering** (FR-016, the annotated toolpath PNG) is a **separate,
non-determinism-critical** output. The constitution only requires the preview be
"equivalent," not byte-identical. We render it with a pure-JS canvas
(`@napi-rs/canvas` is tempting but native; prefer pure-JS `pureimage`, or encode
a hand-built RGBA buffer with `pngjs`) so even the preview avoids native deps.
This is a deliberate split: **gcode = byte-identical (pure-JS, pinned);
preview = visually equivalent (looser)**.

**Alternatives rejected**:
- **`sharp` / libvips** — fast and ergonomic, but native + version-sensitive →
  fails the byte-identical guarantee. This is the single most important "no" in
  this document.
- **`canvas` (node-canvas / Cairo)** — native, same class of cross-platform
  variance; rejected for the render path for the same reason.
- **`upng-js`** — viable pure-JS PNG alternative to `pngjs`; kept as a fallback
  but `pngjs` is more widely used and maintained. Either is acceptable provided
  the version is pinned and golden-verified.

---

## 8. G-code determinism strategy — fixed formatting + canonical emission

**Decision**: Beyond the `fmtNum` rule (§4), the emitter guarantees determinism
by: (a) a **canonical line builder** that always emits words in a fixed order
(`G`, `X`, `Y`, `Z`, `I`, `J`, `F`, `S`, `M`) with single spaces and `\n` line
endings; (b) a fixed, documented **preamble** (`G21 G90 M5 S0`, FR-015) and
**postamble** (park move + `M5`); (c) operations emitted strictly in
`operations[]` array order (FR-003); (d) deterministic intra-operation ordering
(raster: top-to-bottom rows, boustrophedon scan; vector: paths in document order,
each path traversed from its first point); (e) the etchspec **version string and
a hash of the project bytes** written as `;` header comments so output is
self-identifying without embedding a clock; (f) **no locale, no `Date`, no
`Math.random`** anywhere in the engine (enforced by an ESLint rule banning those
identifiers in the engine package).

**Rationale**: FR-010, FR-011, FR-015, SC-001. Float formatting alone is
necessary but not sufficient — word order, line endings, and operation ordering
must also be pinned, or two "correct" emitters could disagree byte-for-byte.

**Alternatives rejected**:
- **`toFixed`-only formatting** — leaves `-0`, locale, and exponential edge
  cases (see §4). Rejected.
- **Embedding a timestamp/UUID in the header** — directly violates "no clocks/
  randomness." We use a content hash instead.
- **CRLF or platform line endings** — non-deterministic across OSes; we force
  `\n`.

---

## 9. SQLite — `better-sqlite3`

**Decision**: `better-sqlite3` for job-run history persistence (FR-028), with a
tiny hand-rolled migration runner (FR-056).

**Rationale**: Job history is small, local, single-user, and the access pattern
is simple synchronous writes at job-lifecycle boundaries (start/end/error).
`better-sqlite3` is synchronous (no async ceremony for trivial inserts), fast,
battle-tested, and stores to a single file alongside the projects dir.
Synchronous is fine here because history writes are off the gcode hot path and
off the realtime streaming loop. Migrations + first-run schema creation are a few
`exec` statements gated on a `schema_version` table (idempotent, FR-056).

**Alternatives rejected**:
- **`node:sqlite`** (Node ≥ 22 built-in) — attractive (zero deps) but still
  flagged/experimental at our target Node; revisit later. `better-sqlite3` is
  the safe choice now.
- **An ORM (Prisma/Drizzle)** — overkill for one `job_runs` table; Prisma adds a
  heavy engine + codegen step. Drizzle is lighter and a reasonable future move,
  but raw SQL is smallest-design-that-works (governance: complexity must earn
  its place).
- **`sql.js` (wasm)** — slower, needs a persistence shim; no benefit here.

---

## 10. WebSocket library — `@fastify/websocket` (ws)

**Decision**: `@fastify/websocket`, which wraps the `ws` library, for the live
status/progress channel (FR-027). Protocol defined in `api.md`.

**Rationale**: Keeps the WS endpoint inside the same Fastify app (one server,
one lifecycle, one graceful-shutdown path FR-054, shared Pino logger and
correlation IDs FR-050). `ws` is the standard, dependency-light Node WS impl.
Status frames are JSON; the server polls GRBL `?` on a fixed interval and
broadcasts state/MPos/progress to connected clients.

**Alternatives rejected**:
- **Socket.IO** — its own framing/reconnect protocol and client lib are more
  than we need; the browser's native `WebSocket` + a small JSON envelope is
  enough, and it keeps the wire contract trivially reproducible for the MCP
  `machine.subscribe` tool.
- **SSE** — one-directional; we want the same channel open for future
  bidirectional needs and it's cleaner to standardize on WS for the one live
  surface.

---

## 11. Config — TOML via `smol-toml`, three-layer precedence

**Decision**: Config loaded as **defaults → TOML config file → environment
variables** (FR-052), with the file parsed by **`smol-toml`** and the merged
result validated by a schema (the same validator family used for projects, e.g.
`zod` or `ajv` — see §13) failing fast on error. Secrets only via env (FR-052).

**Rationale**: TOML is the settled config format (interview-notes / spec
"Enterprise Infrastructure Decisions") and matches the Python reference's
`machine.toml`. `smol-toml` is a small, spec-compliant, actively-maintained
pure-JS TOML 1.0 parser — fewer deps than the older `@iarna/toml`, and pure-JS
keeps it Nix/portability-friendly. The machine profile (bed size, transport
type, host/port or tty, spindle max) is config, mirroring the reference
`Machine` dataclass.

**Alternatives rejected**:
- **`@iarna/toml`** — works but larger and less actively maintained than
  `smol-toml`.
- **JSON/YAML config** — TOML was chosen in interview; YAML adds an anchor/alias
  footgun and a heavier parser; JSON has no comments (poor for a hand-edited
  machine profile).
- **A full config framework (`convict`, `nconf`)** — more surface than a
  three-layer merge + one schema validate needs.

---

## 12. Test runner — Vitest

**Decision**: **Vitest** for unit, golden/determinism, and integration tests;
Playwright (driven via mcp-browser, headless Chromium) for E2E (per spec
Testing section).

**Rationale**: Vitest shares Vite's transform pipeline (the UI already uses
Vite), runs TypeScript/ESM with zero extra config, has fast watch mode, built-in
snapshot support (useful for golden gcode, though we additionally assert a SHA
for byte-identity, SC-001), and a first-class `expect` API. It runs the engine,
the fake Transport, and the MCP servers (over their real stdio protocol) in-
process for integration tests (Principle VII: real behavior, not mocks of our
own code).

**Alternatives rejected**:
- **Jest** — slower on ESM/TS, needs `ts-jest`/babel config; no benefit over
  Vitest given we already run Vite.
- **node:test** — leaner deps but thinner snapshot/watch ergonomics; revisit if
  we want to drop Vitest, but Vitest's golden-snapshot support pays for itself.

---

## 13. Schema validation library — Zod (with JSON Schema export)

**Decision**: Define the project schema and config schema **once** in
`@etchspec/types` using **Zod**, and derive the **published JSON Schema**
(FR-004) via `zod-to-json-schema`. Fastify route validation uses the same
schemas; MCP tool input schemas are derived from the same Zod definitions.

**Rationale**: Principle III (shared types, defined once, never duplicated
across a process boundary). Zod gives us TypeScript types *and* runtime
validation from a single source, and exports JSON Schema for the "published JSON
Schema" the spec requires (FR-004) and for the MCP tool `inputSchema` (which the
MCP SDK expects as JSON Schema). This is the linchpin that keeps UI, engine, and
both MCP servers "provably in sync."

**Alternatives rejected**:
- **Ajv + hand-written JSON Schema as source** — then TS types must be generated
  *from* JSON Schema (`json-schema-to-ts`), which is clunkier and less ergonomic
  for engine code than Zod-first. Either direction satisfies "defined once"; Zod-
  first is the better DX and the more common 2026 choice.
- **TypeBox** — fine alternative (JSON-Schema-native, great Fastify fit); a close
  second. Zod chosen for broader familiarity and richer refinement messages for
  the field-level validation errors FR-004 demands.
- **io-ts / valibot** — valibot is lighter but its JSON-Schema export story is
  less mature; io-ts is less ergonomic.

---

## 14. MCP SDK — `@modelcontextprotocol/sdk` (TypeScript)

**Decision**: Both MCP servers built on the official **`@modelcontextprotocol/sdk`**
(TypeScript), served over **stdio** (the standalone-runnable transport,
FR-042/spec Testing), with tool input schemas derived from the shared Zod
definitions (§13).

**Rationale**: It's the official, maintained SDK; using it guarantees protocol
conformance so the integration tests can drive the servers "over their real
protocol" (Principle VII, SC-007). stdio makes the machine-control server
trivially **runnable standalone** (FR-042) — an agent spawns it next to a
locally-wired laser, no web server required. The two-server split (authoring =
no hardware; machine-control = touches the laser, enforces the same job lock +
safety) is the settled MCP decomposition.

**Alternatives rejected**:
- **A hand-rolled JSON-RPC MCP impl** — re-implements the spec, risks drift,
  and the "real protocol" testing rule would then be testing our reimplementation.
- **HTTP/SSE-only MCP transport** — stdio is the simplest standalone story for a
  locally-spawned machine server; we can add an HTTP transport later if a remote
  agent needs it, but it's not required for v1.

---

## 15. Logging — Pino (settled)

**Decision**: Pino structured JSON logging, 5 levels, correlation IDs threaded
through HTTP requests, WS connections, job lifecycle, and both MCP servers;
destination configurable (FR-050). Fastify's native Pino integration is used for
the server; the MCP servers and engine take an injected Pino logger.

**Rationale**: Settled (constitution Principle VII "structured logging"; spec
FR-050). Pino is the standard structured logger for Node, low-overhead, and the
correlation-ID pattern lets a single job's UI request, gcode render, and stream
events be traced together.

**Alternatives rejected**: Winston (slower, heavier), `console` (unstructured) —
both fail the "structured JSON + correlation IDs" requirement.

---

## 16. Recorded user pushbacks & scope boundaries (not re-litigated)

These came directly from the interview and constrain the above:
- **"Lightweight / fewer deps" → Preact over React** (§2), pure-JS decoders over
  native `sharp`/`canvas` (§7), `smol-toml` over heavier config frameworks (§11).
- **"It's just an app; the host is out of scope"** — no decision here concerns
  *where* etchspec runs (Pi/desktop/etc.); Transport selection is pure config
  (§5), and there is no deployment/packaging research item by design.
- **No multi-user auth** — single-user trusted-LAN; no auth library is
  researched. CORS is restrictive-by-config (FR-053); a token gate is
  `[DEFERRED]` per the spec's documented security boundary.
- **GRBL + SVG/raster only** — no DXF/AI/PDF parser and no non-GRBL post-
  processor is researched; keeps the deterministic engine contract small.

---

## Decision summary table

| Area | Decision | Determinism-critical? |
|------|----------|-----------------------|
| Monorepo | pnpm workspaces | indirectly (no phantom deps) |
| UI | Preact + Vite | no |
| Server | Fastify (+ ws, multipart, helmet, cors) | no |
| Render | pure sync `render()`, I/O at loader boundary | **yes** |
| Float format | shared `fmtNum`, fixed decimals, no `-0`, no exp | **yes (rule §4)** |
| Transport | `node:net` (TCP) + `serialport` (USB) + Fake | no (but porting rules: never `0x18`, use `$X`) |
| SVG | `svgson` + path parser + own flattener (subset) | **yes** |
| Raster decode | **pure-JS `pngjs`/`jpeg-js`, NOT sharp/libvips** | **yes (core risk §7)** |
| Gcode emission | canonical word order, fixed preamble, `\n`, content hash header | **yes** |
| SQLite | `better-sqlite3` + tiny migration runner | no |
| WebSocket | `@fastify/websocket` (ws), JSON frames | no |
| Config | TOML via `smol-toml`, defaults→file→env | no |
| Tests | Vitest (+ Playwright/mcp-browser E2E) | enforces it |
| Schema | Zod (single source) → JSON Schema + TS types | enforces it |
| MCP | `@modelcontextprotocol/sdk` over stdio, 2 servers | no |
| Logging | Pino, JSON, correlation IDs | no |
