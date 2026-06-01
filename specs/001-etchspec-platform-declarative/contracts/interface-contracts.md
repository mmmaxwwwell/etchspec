# Contract: Internal interface contracts (IC-001…)

**Feature**: `001-etchspec-platform-declarative`

These are the **internal** contracts between packages/tasks in the pnpm
monorepo — the seams that let the engine, transport, job controller, server, UI,
and the two MCP servers be built and tested independently while staying provably
in sync (Principle III). The **external** wire contracts are in `api.md` (REST/WS)
and `mcp-tools.md` (MCP). The **project schema** (`project.json`,
`operations[]`, the four op types) is defined in the data model and surfaced
here via IC-007.

Package map (referenced below):

| Package | Role |
|---------|------|
| `@etchspec/types` | shared types + Zod schemas (single source of truth) |
| `@etchspec/loader` | reads a project folder → `LoadedProject` (all I/O + decode here) |
| `@etchspec/engine` | pure `render(LoadedProject)` |
| `@etchspec/transport` | `Transport` impls: TCP, serial, fake |
| `@etchspec/job-control` | streamer + job lock + safety (uses transport) |
| `apps/server` | Fastify REST/WS |
| `apps/ui` | Preact |
| `apps/mcp-authoring`, `apps/mcp-machine` | MCP servers |

---

## IC table

| IC | Name | Producer | Consumer(s) | Specification |
|----|------|----------|-------------|---------------|
| **IC-001** | `Transport` interface | `@etchspec/transport` | `@etchspec/job-control`, `apps/mcp-machine`, `apps/server` | See §IC-001. Single-client line/realtime/status channel to GRBL. |
| **IC-002** | `render()` signature + output | `@etchspec/engine` | server, both MCP, UI (via server) | See §IC-002. Pure fn `LoadedProject → RenderResult`. |
| **IC-003** | `LoadedProject` (loader output) | `@etchspec/loader` | `@etchspec/engine` | See §IC-003. Validated manifest + **decoded** assets; the I/O & determinism boundary. |
| **IC-004** | Job-controller ↔ transport | `@etchspec/job-control` | server, `apps/mcp-machine` | See §IC-004. Char-counting stream, job lock, abort-on-error, lifecycle events. |
| **IC-005** | Shared types package = source of truth | `@etchspec/types` | all | See §IC-005. Types + Zod + JSON-Schema export defined once. |
| **IC-006** | Config contract | `@etchspec/config` (in types) | server, both MCP, transport | See §IC-006. defaults→TOML→env; machine profile. |
| **IC-007** | Project schema (`project.json`) | data model / `@etchspec/types` | loader, engine, server, MCP, UI | See §IC-007. Folder + manifest + `operations[]` + 4 op types. |
| **IC-008** | Engine ↔ preview emitter | `@etchspec/engine` | server (`preview.png`), UI (interactive) | See §IC-008. Segment list + report → preview. |
| **IC-009** | Error hierarchy | `@etchspec/types` | server, MCP, all | See §IC-009. `AppError` subclasses → codes → HTTP (FR-051). |

---

## IC-001 — `Transport` interface

**Producer**: `@etchspec/transport` · **Consumers**: `@etchspec/job-control`,
`apps/mcp-machine`, `apps/server`.

Ports the reference `GrblClient` (`reference/python-prototype/laser_common.py`).
The engine and job-control know nothing about *where* the laser is (Principle V).

```ts
export interface Transport {
  /** Open the single-client connection. MUST drain any greeting.
   *  MUST NOT send 0x18 (Ctrl-X soft reset) — the WiFi bridge drops the
   *  socket on 0x18. Use sendLine("$X") to clear alarms instead.
   *  Rejects with MachineBusyError if the bridge is already held (single-client),
   *  TransportError on connect failure/timeout. */
  connect(): Promise<void>;

  /** Send one G-code/system line (the impl appends "\n"); read replies until
   *  "ok" (resolve with intermediate [...] / <...> lines) or "error:"/"ALARM:"
   *  (reject with TransportError carrying the GRBL code). */
  sendLine(line: string): Promise<string[]>;

  /** Send a single realtime byte with NO newline: "?" 0x3F, "!" 0x21 (feed-hold),
   *  "~" 0x7E (cycle-start), 0x85 (jog cancel). 0x18 is intentionally NOT
   *  permitted through this method. */
  realtime(byte: number): Promise<void>;

  /** Send "?" and parse the realtime <...> report. */
  status(): Promise<MachineStatus>;

  /** Low-level reader the streamer uses for char-counting: resolves the next
   *  line ("ok" | "error:n" | "ALARM:n" | "[...]" | "<...>"). */
  readLine(): Promise<string>;

  /** Release the connection so another client (phone app/LightBurn) can attach.
   *  ALWAYS called when idle. Idempotent. */
  close(): Promise<void>;

  readonly kind: "tcp" | "serial" | "fake";
}

export interface MachineStatus {
  state: "Idle"|"Run"|"Hold"|"Alarm"|"Jog"|"Home"|"Door"|"Check"|"Unknown";
  mpos: [number, number, number];      // mm
  wco?: [number, number, number];
  feedSpeed?: { feed: number; spindle: number };
  raw: string;                          // original <...> body
}
```

**Semantics (field-level):**
- **Single-client**: at most one open `Transport`. `connect()` on a busy bridge →
  `MachineBusyError`. `close()` is always invoked when idle (FR-023).
- **Never 0x18 on connect** (porting note `laser_common.py:14`); `$X` clears
  alarms (FR-023).
- **GRBL RX buffer = 127 bytes** (`GRBL_RX_BUFFER`) is the char-counting bound;
  exposed as a constant for IC-004, not on the interface.
- **Fake impl** emulates `ok`/`error:`/`ALARM:`/`<...>` and is the test seam
  (FR-020, SC-003). It MUST be able to inject an `error:`/`ALARM:` mid-stream to
  test abort.
- `state` parsing mirrors `_parse_status` (split on `|`, first field = state,
  `MPos`/`WPos`/`WCO` → number triples).

---

## IC-002 — `render()` signature + output

**Producer**: `@etchspec/engine` · **Consumers**: server, both MCP (via core),
UI (via server).

```ts
export function render(
  project: LoadedProject,                 // IC-003
  opts?: { boundsMode?: "error" | "clamp" } // default "error" (FR-013)
): RenderResult;

export interface RenderResult {
  gcode: string;                          // full program, "\n" line endings
  gcodeSha256: string;                    // hex; byte-identity proof (SC-001)
  preview: PreviewModel;                  // IC-008 (segments, not pixels)
  report: Report;
}

export interface Report {
  bbox: { minX: number; minY: number; maxX: number; maxY: number };
  sizeMm: { x: number; y: number };
  operationCount: number;
  estimatedSeconds: number;
  perOperation: { index: number; type: OperationType; estimatedSeconds: number }[];
  version: string;                        // engine version baked into gcode header
  warnings: string[];                     // clamp warnings, empty-program note, …
}
```

**Purity & determinism contract (Principle I/II, FR-010/011/015):**
- **Pure & synchronous**: no `fs`, `net`, `Date`, `Math.random`, locale, or env
  reads. An ESLint rule bans those identifiers in this package.
- All decoding/parsing already happened in the loader (IC-003); the engine
  operates on in-memory pixel buffers and flattened polylines only.
- **Float formatting**: every emitted number goes through the shared `fmtNum`
  helper — X/Y/Z/I/J = 3 decimals, F = 0, S = 0; leading zero for |n|<1; no
  `-0.000`; never exponential (`research.md` §4/§8).
- **Canonical emission**: fixed word order `G X Y Z I J F S M`, single spaces,
  `\n` endings; preamble `G21 G90 M5 S0` (FR-015); park + `M5` trailer; `;`
  header comments carry `version` + a hash of the project bytes (no clock).
- **Operation order = `operations[]` order** (IC-007 / FR-003); intra-op order is
  fixed (raster boustrophedon top→bottom; vector paths in document order from
  first point).
- **Bounds**: out-of-bed geometry → `RenderError` in `"error"` mode; `"clamp"`
  mode clamps + appends a `warnings` entry (FR-013). Empty `operations[]` →
  succeeds, 0 time, empty preview, warning (spec edge case).
- **Same `LoadedProject` + same engine version ⇒ identical `gcode` and
  `gcodeSha256`** (SC-001).

---

## IC-003 — `LoadedProject` (loader output) — the I/O & determinism boundary

**Producer**: `@etchspec/loader` · **Consumer**: `@etchspec/engine`.

The loader is the **only** place that does file I/O, image **decode**, and SVG
**parse**. Isolating it here keeps the engine pure and confines the
decode-determinism risk (`research.md` §7) to one auditable module.

```ts
export interface LoadedProject {
  manifest: ProjectManifest;              // IC-007, already schema-validated
  assets: Map<string, LoadedAsset>;       // keyed by asset filename
  sourceHash: string;                     // sha256 of canonicalized project bytes
}

export type LoadedAsset = RasterAsset | VectorAsset;

export interface RasterAsset {
  kind: "raster";
  width: number; height: number;          // pixels
  /** Deterministic grayscale buffer (one byte/pixel, 0=black..255=white),
   *  decoded by a PURE-JS decoder (pngjs / jpeg-js) — NEVER libvips/sharp,
   *  so the buffer is bit-identical across platforms (research.md §7). */
  gray: Uint8Array;
  dpi?: number;
}

export interface VectorAsset {
  kind: "vector";
  /** SVG flattened to polylines by our own fixed-tolerance subdivision
   *  (deterministic segment counts). Coordinates in mm after viewBox/units
   *  normalization. Closed flag drives engrave-vector-fill. */
  paths: { points: [number, number][]; closed: boolean }[];
  widthMm: number; heightMm: number;
}
```

**Contract:**
- Loader **validates** the manifest against the Zod/JSON schema (IC-005/IC-007)
  and that every `operation.asset` exists in `assets/` before producing a
  `LoadedProject`; otherwise throws `ValidationError` with a field-level `path`
  (FR-004). Never partial.
- Untrusted-input rules (FR-005) live here for the upload path: MIME/size checks,
  zip-slip rejection, no SVG script/entity expansion.
- `sourceHash` is the value the engine embeds in the gcode header (no clock).
- **Determinism guarantee**: given the same project bytes, the loader yields a
  bit-identical `LoadedProject` (same `gray` buffers, same flattened `paths`)
  regardless of host — this is what makes IC-002's byte-identity achievable.

---

## IC-004 — Job-controller ↔ transport

**Producer**: `@etchspec/job-control` · **Consumers**: `apps/server`,
`apps/mcp-machine`.

The job controller owns the **single job lock**, the **character-counting
streamer**, the **abort/safety** logic, and the **lifecycle events**. Both the
Fastify server and the machine MCP server consume *this* — they never stream
gcode themselves — which is how UI + MCP share one lock and one safety path
(FR-025/042; SC-005/007). Ports `stream_program` + `abort_motion`.

```ts
export interface JobController {
  /** Acquire the lock and stream `gcode` via char-counting (RX=127). Emits
   *  lifecycle events. Rejects with ConflictError("job_already_running") if the
   *  lock is held. */
  start(args: { projectId: string; gcode: string; lock: JobLock }): Promise<JobHandle>;

  frame(args: { projectId: string; bbox: BBox; power: number; feed: number; cycles: number }): Promise<JobHandle>;
  dryRun(args: { project: LoadedProject; boundsMode?: "error"|"clamp" }): Promise<DryRunReport>; // no transport

  pause(jobId: string): Promise<Job>;     // realtime("!")
  resume(jobId: string): Promise<Job>;    // realtime("~")
  stop(jobId: string): Promise<Job>;      // feed-hold + M5 + release (abort)

  jog(args: JogArgs): Promise<JogResult>; // soft-limit clamped
  home(): Promise<void>;                  // "$H"
  unlock(): Promise<void>;                // "$X"  (NEVER 0x18)
  center(args: { feed: number }): Promise<JogResult>;

  onEvent(cb: (e: JobEvent) => void): () => void; // status/progress/lifecycle
}

export type JobEvent =
  | { type: "status"; status: MachineStatus; progress?: number }
  | { type: "job"; event: "started"|"progress"|"paused"|"resumed"|"completed"|"stopped"|"failed";
      jobId: string; progress?: number; linesAcked?: number; result?: JobResult;
      grblError?: string; message?: string };
```

**Safety/lock semantics (the load-bearing rules):**
- **Single job lock**: exactly one of {frame, start} may hold it. A second
  `start` (from UI *or* MCP) → `ConflictError("job_already_running")` (SC-005).
  `jog`/`home`/`center` require the lock free → `ConflictError` if a job runs.
- **Char-counting**: keep ≤127 bytes in flight; refill on each `ok` (FR-021,
  `GRBL_RX_BUFFER`). `progress = linesAcked / linesTotal`.
- **Abort on fault**: any `error:`/`ALARM:` mid-stream → `realtime("!")` then
  `sendLine("M5")`, mark `failed` with the GRBL code, **release the transport**
  (FR-022). Same path on transport disconnect/timeout (best-effort `M5`).
- **stop** is idempotent; stopping a finished job returns its terminal state.
  start-while-running, pause-with-no-job, etc. → defined `ConflictError`s (spec
  edge cases).
- **Persistence**: on every lifecycle transition the controller writes the
  job row (project id, settings snapshot, start/end, result, grblError) to
  SQLite (FR-028) — via an injected history store, not directly.
- **Restart reconciliation**: on construction the controller queries machine
  status and closes any orphaned `running` row; it never assumes ownership
  across restart (spec edge case).
- `onEvent` is the source for both the WS broadcast (`api.md` §8) and the MCP
  `machine.subscribe` notifications — one event stream, two transports.

---

## IC-005 — Shared types package = source of truth

**Producer**: `@etchspec/types` · **Consumers**: all.

- The project schema, operation settings, machine profile, config schema, the
  `RenderResult`/`Report`/`Job`/`MachineStatus` shapes, and the error codes are
  **defined once** here as **Zod** schemas; TS types are inferred from them; the
  **published JSON Schema** (FR-004) and each **MCP tool `inputSchema`** are
  exported from the same Zod (`zod-to-json-schema`, `research.md` §13).
- No process boundary re-declares these (Principle III). The Fastify route
  schemas, the loader's validator, and the MCP tool schemas all import from here,
  so the REST wire shapes in `api.md`, the MCP shapes in `mcp-tools.md`, and the
  internal types above are guaranteed identical.
- Versioning: `schemaVersion` lives in the manifest; migrations are versioned and
  migratable (Principle II).

---

## IC-006 — Config contract

**Producer**: `@etchspec/config` (within/alongside `@etchspec/types`) ·
**Consumers**: server, both MCP, transport.

- Precedence **defaults → TOML file → env** (FR-052), parsed by `smol-toml`,
  validated by the shared schema, **fail-fast** on error. Secrets via env only.
- The **machine profile** is config (mirrors the reference `Machine` dataclass):
  `{ transport: "tcp"|"serial"|"fake", tcp?: { host, port }, serial?: { path, baud },
     bed: { x, y, z }, spindleMax, travelFeed, units: "mm" }`.
- Consumed identically by the Fastify server and the standalone machine MCP
  server, so transport selection is pure configuration (Principle V); the
  machine MCP can run with `transport="serial"` next to a locally-wired laser
  (FR-042) or `transport="fake"` in tests.

---

## IC-007 — Project schema (`project.json`)

**Producer**: data model / `@etchspec/types` · **Consumers**: loader, engine,
server, MCP, UI. (Authoritative shape mirrored in `api.md` §3.)

- A project is a **folder**: `project.json` + `assets/` (PNG/JPG/SVG) (FR-001).
- `project.json` declares `schemaVersion`, `name`, `machine` (bed x/y/z +
  `spindleMax` + `units`), and an **ordered `operations[]`** (FR-002).
- Each operation: `type` ∈ **`engrave-raster` | `cut` | `trace` |
  `engrave-vector-fill`**; `asset` (ref into `assets/`); `settings`
  (`power`%, `speed` mm/min, `passes`, type-specific extras — e.g.
  `lineInterval`/`dither` for raster, `fillAngle`/`fillSpacing` for vector-fill);
  `placement` (`x`, `y`, `scale`, `rotation`, `anchor`). **Array order =
  execution order** (FR-003).
- This is the **core contract** (Principle II). The four op types are exactly
  what the engine emits (IC-002 / FR-012). Any other agent writing the data
  model MUST keep these field names — they are load-bearing across `api.md`,
  `mcp-tools.md`, and the ICs above.

---

## IC-008 — Engine ↔ preview emitter

**Producer**: `@etchspec/engine` · **Consumers**: server (`preview.png`,
deterministic-equivalent render), UI (interactive view).

```ts
export interface PreviewModel {
  segments: { x0:number; y0:number; x1:number; y1:number;
              rapid:boolean; power:number; class:"engrave"|"cut"|"trace" }[];
  bbox: { minX:number; minY:number; maxX:number; maxY:number };
  sizeMm: { x:number; y:number };
  estimatedSeconds: number;
}
```

- The engine emits a `PreviewModel` (a **segment list**, not pixels) — ported
  from the reference `Segment`/`ParsedProgram`. Travels are `rapid:true`;
  engrave power shading uses `power` (0..1); cut vs trace via `class` (FR-016).
- The **server** rasterizes this to the annotated `preview.png` with a pure-JS
  renderer (`research.md` §7) — **visually equivalent, not byte-identical** (only
  gcode is byte-identical).
- The **UI** consumes the same `PreviewModel` (delivered via the render response)
  to draw the interactive toolpath, so server preview and UI preview never
  diverge in geometry.

---

## IC-009 — Error hierarchy

**Producer**: `@etchspec/types` · **Consumers**: server, MCP, all packages.

```
AppError (code, httpStatus, message, details?)
 ├─ ValidationError   code=validation_failed  http=422
 ├─ NotFoundError     code=not_found          http=404
 ├─ ConflictError     code=conflict           http=409   (job_already_running is a subtype/detail)
 ├─ MachineBusyError  code=machine_busy       http=409
 ├─ TransportError    code=transport_error    http=502
 └─ RenderError       code=render_failed      http=422
```

- One hierarchy, thrown by loader/engine/transport/job-control, **mapped once** at
  the Fastify boundary to the `api.md` error envelope and at the MCP boundary to
  the `mcp-tools.md` tool-error payload (same codes). Unhandled errors →
  `internal_error` / 500 (FR-051). This is the single mapping both client
  surfaces share, guaranteeing identical error semantics for UI and agents.
