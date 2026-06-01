# Data Model: etchspec platform

**Feature**: `001-etchspec-platform-declarative`
**Phase**: 1 (design)
**Source of truth alignment**: This document is consistent with, and does not
contradict, `spec.md` (FR-001..FR-056), `contracts/api.md` (REST/WS wire shapes),
`contracts/interface-contracts.md` (IC-001..IC-009), `contracts/mcp-tools.md`,
and `contracts/project.schema.json` (the published JSON Schema, FR-004).

The model has two halves:

1. **Declarative project format** (persisted as **folders on disk**, FR-001/028):
   `Project` (manifest) → `Operation` (+ per-type `Settings`) → `Asset`,
   referencing a `MachineProfile`. This is the deterministic render input
   (Principle I/II). Authoritatively schema'd by
   `contracts/project.schema.json`.
2. **Run history** (persisted in **SQLite**, FR-028): `Job` + `JobEvent`, written
   at every job-lifecycle transition by the job controller (IC-004). This is
   *not* part of the determinism contract — it is operational history.

Field tables below give: **name**, **type**, **required**, **constraints**, and
**wire key** (the exact camelCase key on the REST/WS/MCP wire and in
`project.json`; "—" = not serialized / internal only).

---

## 1. Entity overview

```mermaid
erDiagram
    PROJECT ||--o{ OPERATION : "ordered operations[]"
    PROJECT ||--|| MACHINEPROFILE : "machine{}"
    PROJECT ||--o{ ASSET : "assets/ dir"
    OPERATION }o--|| ASSET : "asset ref"
    OPERATION ||--|| PLACEMENT : "placement{}"
    OPERATION ||--|| SETTINGS : "settings{} (per-type)"
    PROJECT ||--o{ JOB : "run history (SQLite)"
    JOB ||--o{ JOBEVENT : "lifecycle log (SQLite)"
```

| Entity | Persistence | Authoritative schema | Notes |
|--------|-------------|----------------------|-------|
| Project (manifest) | filesystem (`<projectsDir>/<id>/project.json`) | `project.schema.json` root | `id` = folder name |
| Operation (+ Settings variants) | inside `project.json` | `project.schema.json` `$defs/operation` | discriminated union on `type` |
| Asset | filesystem (`<projectsDir>/<id>/assets/...`) | MIME/size/path rules (FR-005) | referenced by `operation.asset` |
| MachineProfile (bed reference) | inside `project.json` (`machine{}`) | `project.schema.json` `$defs/machine` | also a runtime config profile (IC-006) |
| Job | SQLite `job` table | §6 schema | run-history row |
| JobEvent / log | SQLite `job_event` table | §6 schema | append-only lifecycle log |

---

## 2. Project (manifest)

The on-disk `project.json`. A project is a **folder**: this manifest plus an
`assets/` directory (FR-001/002). `operations[]` order **is** execution order
(FR-003). Same project bytes + same engine version ⇒ byte-identical G-code
(FR-011).

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| Project id | string | yes (implicit) | = folder name; `^[a-z0-9-_]+$`; unique; validated against path traversal (api.md §3). Not stored *inside* the manifest — it is the directory name. | `id` (wire summary only) |
| Schema version | integer | yes | `const 1` (FR-002). Bumped + migrated on breaking change (Principle II). | `schemaVersion` |
| Name | string | no | 1–200 chars. Human label; part of project bytes/source hash. | `name` |
| Description | string | no | ≤2000 chars. | `description` |
| Machine / bed reference | MachineProfile | yes | See §5. | `machine` |
| Operations | Operation[] | yes | ordered; `minItems: 0` (empty = valid zero-motion program). | `operations` |

Derived (wire summary, `Project` in api.md §3 — not stored): `operationCount`
(= `operations.length`), `updatedAt` (folder mtime, ISO 8601).

**Determinism**: `name`/`description` affect output only as part of the project
bytes hashed into the G-code header comment (`sourceHash`, IC-003); they do not
change geometry. See §8.

---

## 3. Operation (+ per-type Settings)

Each operation places **one** asset and processes it with a type-specific
toolpath. Common envelope, discriminated on `type` (FR-003, IC-007). The
authoritative shape is `project.schema.json` `$defs/operation` (a `oneOf` over
the four types, each with `additionalProperties:false`).

### 3.1 Operation envelope

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| Id | string | no | 1–100 chars. Stable handle for UI/MCP/history. **Does not affect render order** (array index does). | `id` |
| Asset | string | yes | Ref into `assets/`; must exist; no traversal (see §4, FR-004/005). | `asset` |
| Type | enum | yes | `engrave-raster` \| `cut` \| `trace` \| `engrave-vector-fill`. Discriminator for `settings`. | `type` |
| Settings | object | yes | Shape determined by `type` — see §3.3–3.6. Always has `power`/`speed`/`passes`. | `settings` |
| Placement | Placement | yes | See §3.2. | `placement` |

**Asset/type compatibility** (cross-entity, §7): `engrave-raster` requires a
**raster** asset (PNG/JPG); `cut` / `trace` / `engrave-vector-fill` require a
**vector** asset (SVG). Enforced by the loader, not by JSON Schema alone.

### 3.2 Placement

Affine placement on the bed: engine applies **scale, then rotation about the
anchor, then translation by (x,y)**. Resulting geometry MUST stay within the bed
(FR-013).

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| X | number | yes | mm; `0 ≤ x ≤ 10000`; resulting geometry within `[0, bedX]` (render-time soft limit). | `x` |
| Y | number | yes | mm; `0 ≤ y ≤ 10000`; resulting geometry within `[0, bedY]`. | `y` |
| Scale | number | no | `>0`, ≤1000; default `1.0`. Uniform. | `scale` |
| Rotation | number | no | degrees; `-360..360`; default `0`; CCW positive. | `rotation` |
| Anchor | enum | no | 9-point box anchor; default `bottom-left` (matches GRBL origin + api.md). | `anchor` |

### 3.3 Settings — common base (all types)

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| Power | number | yes | percent `0..100`; → `S = round(power/100 * spindleMax)`. `0` = laser off. | `power` |
| Speed | number | yes | mm/min; `>0`, ≤100000 (the `F` word). | `speed` |
| Passes | integer | yes | `1..1000`; toolpath repeats. Trace/raster usually 1; cut often >1. | `passes` |

### 3.4 Settings — `engrave-raster` extras

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| DPI | number | yes | `>0`, ≤2000. Resample resolution → scan pixels. | `dpi` |
| Line interval | number | yes | mm; `>0`, ≤100. Scan step in Y; smaller = denser. | `lineInterval` |
| Dither | enum | no | `none`\|`atkinson`\|`floyd-steinberg`\|`ordered`; default `none`. All deterministic (no RNG). `none` = continuous S modulation. | `dither` |
| Grayscale mode | enum | no | `luminance`\|`average`\|`red`\|`green`\|`blue`; default `luminance`. RGB(A)→0..1 darkness. | `grayscale` |
| Overscan | number | no | mm; `0..50`; default `0`. Lead-in/out travel so the gantry is at speed before firing. | `overscan` |
| Max power | number | no | percent `0..100`. Power ceiling for darkest pixels; lighter pixels scale below it. If omitted, `power` is the ceiling. Validator recommends `maxPower ≥ power`. | `maxPower` |

### 3.5 Settings — `cut` extras

No extras beyond base. `passes` is the primary depth control (frequently >1).
Requires a vector (SVG) asset. (`power`/`speed`/`passes` only.)

### 3.6 Settings — `trace` extras

No extras beyond base (score/outline at low power). Requires a vector asset.
(`power`/`speed`/`passes` only.)

### 3.7 Settings — `engrave-vector-fill` extras

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| Hatch angle | number | yes | degrees; `-360..360`; default `0` (0 = horizontal). Deterministic. | `hatchAngle` |
| Hatch spacing | number | yes | mm; `>0`, ≤100. Perpendicular distance between hatch lines; smaller = denser/darker. | `hatchSpacing` |

> **Naming note**: the load-bearing extras are `hatchAngle`/`hatchSpacing`
> (this data model + `project.schema.json`). `api.md` §3 mentions
> `fillAngle`/`fillSpacing` illustratively; the authoritative published-schema
> keys are `hatchAngle`/`hatchSpacing`, and the Zod source (IC-005) emits those.

---

## 4. Asset

A file under `<projectsDir>/<id>/assets/`. Decoded **only** by the loader
(IC-003) — the determinism + untrusted-input boundary (FR-005).

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| Path | string | yes | Relative to `assets/`; 1–1024 chars; no leading `/`, no `..`, no `\`, no NUL (zip-slip/traversal, FR-005). Pattern enforced in `assetRef`. | (the `asset` string) |
| Kind | enum | yes (derived) | `raster` (PNG/JPG) \| `vector` (SVG). Derived from MIME, not stored in manifest. | — |
| MIME | enum | yes (upload) | `image/png` \| `image/jpeg` \| `image/svg+xml` (+ `application/zip` only as a bundle wrapper). Others rejected (FR-005). | — |
| Size | int (bytes) | yes (upload) | ≤ configured max per-asset / max bundle size (FR-005, config IC-006). | — |

Loaded forms (IC-003, in-memory, never serialized): `RasterAsset {width,
height, gray: Uint8Array, dpi?}` (pure-JS decode, never libvips) and
`VectorAsset {paths[], widthMm, heightMm}` (own fixed-tolerance flattener). SVG
scripts/entities/external refs are **never** expanded (FR-005).

---

## 5. MachineProfile (bed reference)

Embedded in `project.json` as `machine{}` (so a project is self-contained and
deterministic). The **same shape** also appears as the runtime machine profile
in config (IC-006), which additionally carries transport selection
(`transport`, `tcp`/`serial`, `travelFeed`) that is *not* part of `project.json`.

| Field | Type | Required | Constraints | Wire key |
|-------|------|----------|-------------|----------|
| Profile name | string | no | 1–100 chars; informational (e.g. `atomstack-a40-pro-v2`). | `profile` |
| Bed X | number | yes | mm; `>0`, ≤10000. Ref = 400. | `bedX` |
| Bed Y | number | yes | mm; `>0`, ≤10000. Ref = 392. | `bedY` |
| Bed Z | number | yes | mm; `>0`, ≤10000. Ref = 40. | `bedZ` |
| Spindle max | integer | yes | `1..100000`. S at 100% power (GRBL `$30`). Ref = 1000. `S = round(power/100 * spindleMax)`. | `spindleMax` |
| Units | enum | yes | `const "mm"` (engine emits G21). | `units` |

> **Wire bed shape**: `api.md` §3 nests the bed as
> `machine.bed.{x,y,z}` in its illustrative payload. The published JSON Schema
> (`project.schema.json`) and this data model use the **flat** `bedX`/`bedY`/
> `bedZ` + `spindleMax` + `units` form; the Zod source of truth (IC-005) is the
> flat form, and the `machine.bed.x/y/z` notation in api.md is the same data
> presented nested. Implementations MUST follow `project.schema.json`.

---

## 6. SQLite — job run history (FR-028, FR-056)

Persisted via **`better-sqlite3`** (research §9). Single file alongside the
projects dir. Synchronous writes at job-lifecycle boundaries (off the gcode hot
path and off the realtime stream loop). Two domain tables (`job`, `job_event`)
plus a `schema_migration` bookkeeping table.

### 6.1 DDL

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- Migration bookkeeping (idempotent first-run + upgrades, FR-056).
CREATE TABLE IF NOT EXISTS schema_migration (
  version     INTEGER PRIMARY KEY,         -- migration number applied
  name        TEXT    NOT NULL,            -- human label
  applied_at  TEXT    NOT NULL             -- ISO 8601 UTC
);

-- One row per job run (frame or burn). Mirrors the wire Job (api.md §6).
CREATE TABLE IF NOT EXISTS job (
  id                 TEXT    PRIMARY KEY,   -- ULID/UUID (wire: jobId)
  project_id         TEXT    NOT NULL,      -- folder name (wire: projectId)
  kind               TEXT    NOT NULL       -- 'burn' | 'frame'
                       CHECK (kind IN ('burn','frame')),
  state              TEXT    NOT NULL       -- current/terminal state (see §7 FSM)
                       CHECK (state IN ('queued','framing','running','paused',
                                        'completed','failed','stopped')),
  result             TEXT                   -- terminal outcome, NULL while live
                       CHECK (result IS NULL OR result IN ('completed','failed','stopped')),
  gcode_sha256       TEXT,                  -- byte-identity proof of streamed program (SC-001)
  lines_total        INTEGER NOT NULL DEFAULT 0,
  lines_acked        INTEGER NOT NULL DEFAULT 0,
  progress           REAL    NOT NULL DEFAULT 0   -- 0..1 = lines_acked/lines_total
                       CHECK (progress >= 0 AND progress <= 1),
  grbl_error         TEXT,                  -- e.g. 'error:9' / 'ALARM:1' on abort (FR-022)
  settings_snapshot  TEXT    NOT NULL,      -- JSON: manifest snapshot at start (FR-028)
  created_at         TEXT    NOT NULL,      -- ISO 8601 UTC (row insert)
  started_at         TEXT,                  -- ISO 8601 UTC (transition -> running/framing)
  ended_at           TEXT,                  -- ISO 8601 UTC (terminal)
  correlation_id     TEXT                   -- ties to Pino logs (FR-050)
);

-- Append-only lifecycle / status log for a job (the JobEvent entity).
CREATE TABLE IF NOT EXISTS job_event (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id       TEXT    NOT NULL REFERENCES job(id) ON DELETE CASCADE,
  seq          INTEGER NOT NULL,            -- per-job monotonic ordinal
  event        TEXT    NOT NULL             -- mirrors WS job events (api.md §8.3)
                 CHECK (event IN ('started','progress','paused','resumed',
                                  'completed','stopped','failed','transport')),
  progress     REAL    CHECK (progress IS NULL OR (progress >= 0 AND progress <= 1)),
  lines_acked  INTEGER,
  grbl_error   TEXT,
  message      TEXT,
  ts           TEXT    NOT NULL             -- ISO 8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_job_project_created
  ON job (project_id, created_at DESC);     -- list history by project (api.md GET /v1/jobs)
CREATE INDEX IF NOT EXISTS idx_job_state
  ON job (state);                           -- restart reconciliation: find orphaned 'running'/'framing'
CREATE INDEX IF NOT EXISTS idx_job_created
  ON job (created_at DESC);                 -- global recent-jobs list
CREATE UNIQUE INDEX IF NOT EXISTS idx_job_event_job_seq
  ON job_event (job_id, seq);               -- stable per-job ordering, no dup seq
```

### 6.2 Field tables

**`job`** (wire `Job`, api.md §6):

| Column | Type | Required | Constraints | Wire key |
|--------|------|----------|-------------|----------|
| id | TEXT | yes | PK; ULID/UUID. | `jobId` |
| project_id | TEXT | yes | folder name. | `projectId` |
| kind | TEXT | yes | `burn`\|`frame`. | — |
| state | TEXT | yes | FSM state (§7). | `state` |
| result | TEXT | no | NULL while live; else `completed`\|`failed`\|`stopped`. | `result` |
| gcode_sha256 | TEXT | no | streamed program hash. | (render `gcodeSha256`) |
| lines_total | INTEGER | yes | ≥0. | `linesTotal` |
| lines_acked | INTEGER | yes | ≥0, ≤ total. | `linesAcked` |
| progress | REAL | yes | 0..1. | `progress` |
| grbl_error | TEXT | no | GRBL code on abort. | `grblError` |
| settings_snapshot | TEXT(JSON) | yes | manifest snapshot at start. | `settingsSnapshot` |
| created_at | TEXT | yes | ISO 8601 UTC. | — |
| started_at | TEXT | no | ISO 8601 UTC. | `startedAt` |
| ended_at | TEXT | no | ISO 8601 UTC. | `endedAt` |
| correlation_id | TEXT | no | Pino correlation. | (header `X-Correlation-Id`) |

**`job_event`** (wire job-event frames, api.md §8.3):

| Column | Type | Required | Constraints | Wire key |
|--------|------|----------|-------------|----------|
| id | INTEGER | yes | PK autoincrement. | — |
| job_id | TEXT | yes | FK → `job.id`, cascade delete. | `jobId` |
| seq | INTEGER | yes | per-job monotonic; unique with job_id. | — |
| event | TEXT | yes | one of the lifecycle/transport events. | `event` |
| progress | REAL | no | 0..1 (for `progress` events). | `progress` |
| lines_acked | INTEGER | no | for `progress` events. | `linesAcked` |
| grbl_error | TEXT | no | for `failed`. | `grblError` |
| message | TEXT | no | human detail (e.g. `ALARM:1 at line 2446`). | `message` |
| ts | TEXT | yes | ISO 8601 UTC. | `ts` |

### 6.3 Migration approach (FR-056)

- **Runner**: a tiny hand-rolled runner (research §9). On startup it ensures
  `schema_migration` exists, reads `MAX(version)`, then applies every migration
  with a greater version **in order**, each wrapped in a transaction, recording
  `(version, name, applied_at)`. Idempotent: re-runs are no-ops (first-run
  creates the schema; a started node with current schema applies nothing).
- **Migration shape**: an ordered array
  `{ version: number; name: string; up: (db) => void }`. v1 = the DDL in §6.1.
  `up` runs raw `db.exec(sql)`. No down-migrations in v1 (forward-only; a failed
  migration aborts startup, fail-fast per FR-052).
- **Seed** (dev/test only, not a migration): a couple of sample projects + a
  `fake` machine profile (spec "Migration/seed").
- **Restart reconciliation** (IC-004, spec edge case): on construction the job
  controller selects rows in `('running','framing')` (via `idx_job_state`),
  queries machine status, and closes each orphaned row as `failed`/`stopped`
  with an explanatory `job_event` — it never assumes ownership across restart.

---

## 7. Job — state transitions (FR-022/024/025)

The job controller (IC-004) owns the **single job lock**: at most one job is in a
non-terminal state at a time. A second `start`/`frame` while the lock is held →
`ConflictError("job_already_running")` (SC-005). Terminal states are
`completed`, `failed`, `stopped`.

```mermaid
stateDiagram-v2
    [*] --> queued : create job (acquire job lock)

    queued --> framing : start frame (POST /frame)
    queued --> running : start burn (POST /job)\nguard: render ok + hash matches + transport ready

    framing --> running : frame complete, burn requested
    framing --> completed : frame-only complete\naction: M5, release transport
    framing --> stopped : stop (!  + M5)\naction: release transport
    framing --> failed : error:/ALARM:/disconnect\naction: feed-hold(!) + M5 + release

    running --> paused : pause (POST /pause)\naction: realtime("!") feed-hold
    paused --> running : resume (POST /resume)\naction: realtime("~") cycle-start
    paused --> stopped : stop\naction: M5 + release
    paused --> failed : transport fault\naction: best-effort M5 + release

    running --> completed : all lines acked (linesAcked == linesTotal)\naction: park + M5 + release
    running --> stopped : stop (POST /stop)\nguard: idempotent\naction: feed-hold(!) + M5 + release
    running --> failed : error:/ALARM: or disconnect/timeout mid-stream\naction: feed-hold(!) + M5 + mark grblError + release (FR-022)

    completed --> [*]
    failed --> [*]
    stopped --> [*]
```

**Triggers / guards / actions (the load-bearing rules, IC-004):**

| From | To | Trigger | Guard | Action |
|------|----|---------|-------|--------|
| (none) | queued | `frame`/`start` request | job lock free (else `ConflictError`) | acquire lock; insert `job` row; connect transport (single-client; `MachineBusyError` if bridge held) |
| queued | running | start burn | render succeeds (bounds ok, FR-013); `expectGcodeSha256` matches if supplied (else 409); transport reachable | begin char-counting stream (RX≤127, FR-021); `started_at` set; emit `started` |
| queued | framing | frame | as above with framing program | stream bbox trace at safe power (FR-024) |
| running | paused | `pause` | state == running | `realtime("!")`; emit `paused` |
| paused | running | `resume` | state == paused | `realtime("~")`; emit `resumed` |
| running | completed | all `ok` acked | `linesAcked == linesTotal` | park move + `M5`; release transport; `ended_at`, `result=completed`; emit `completed` |
| running/paused/framing | stopped | `stop` | **idempotent** (stopping a terminal job returns its terminal state) | feed-hold `!` + `M5`; release; `result=stopped`; emit `stopped` |
| running/paused/framing | failed | `error:`/`ALARM:` or disconnect/timeout | — | feed-hold `!` + best-effort `M5`; release; record `grbl_error`; `result=failed`; emit `failed` (FR-022) |

**Defined idempotent / conflict responses (spec edge cases):**
`stop` with no running job or on a terminal job → returns terminal state (no
error). `pause` with no running job / wrong state → `ConflictError`. `start`
while running (UI *or* MCP) → `ConflictError("job_already_running")` — exactly
one job runs (SC-005). Empty `operations[]` → render succeeds, 0 lines; starting
is a no-op that immediately reaches `completed` with a warning.

Every transition writes a `job_event` row (§6) and emits the matching
`onEvent` frame, which feeds **both** the WS broadcast (api.md §8) and the MCP
`machine.subscribe` stream (mcp-tools.md) — one event stream, two transports.

---

## 8. Determinism notes — what feeds the render (and the render hash)

Principle I (NON-NEGOTIABLE): same project bytes + same engine version ⇒
**byte-identical** G-code (FR-011, SC-001). The G-code header embeds the engine
`version` and a **`sourceHash`** = SHA-256 of the canonicalized project bytes —
**no clock, no UUID, no `Math.random`** (research §8; IC-002/IC-003).

**Inputs that DO feed the render output (and therefore the hash):**

- **Manifest, byte-canonicalized**: `schemaVersion`, `machine{bedX,bedY,bedZ,
  spindleMax,units}`, and the full ordered `operations[]` — every `type`,
  `asset` ref, `settings` (all base + type-specific fields in §3), and
  `placement` (`x,y,scale,rotation,anchor`). `name`/`description`/`id` feed the
  hash only as project bytes; they have **no geometric effect**.
- **Operation order**: `operations[]` array index = emission order (FR-003).
- **Decoded asset bytes** (via the loader, IC-003): raster `gray` buffers
  (pure-JS decode, never libvips — research §7) and vector `paths` (own
  fixed-tolerance flattener). Same source asset bytes ⇒ bit-identical decode ⇒
  identical contribution.
- **Engine version string** — baked into the header comment; a version bump is
  *allowed* to change output (the determinism guarantee is per-version).

**Inputs that DO NOT affect render output (must never leak in):**

- Wall-clock time, timezone, locale, RNG, environment variables, host OS, Node
  version (pinned decoders/format helpers neutralize the last two). The engine
  package bans `Date`/`Math.random`/`fs`/`net`/locale via an ESLint rule
  (IC-002).
- `boundsMode` changes *validity* (error vs clamp+warn), and `clamp` can change
  emitted coordinates — but for a project whose geometry is in-bounds, both modes
  produce identical gcode. Clamp warnings go to `report.warnings`, not the gcode.
- Job-history rows (SQLite) and `correlation_id` — operational, never in gcode.

**Formatting determinism** (research §4/§8, enforced by the engine, not this
model): every emitted number passes through `fmtNum` (X/Y/Z/I/J = 3 decimals, F
= 0, S = 0; leading zero for |n|<1; no `-0.000`; never exponential); canonical
word order `G X Y Z I J F S M`; `\n` endings; fixed preamble `G21 G90 M5 S0`
(FR-015) + park/`M5` trailer.

---

## 9. Cross-entity constraints (beyond JSON Schema)

These hold across entities and are enforced by the **loader/engine**, because
JSON Schema alone cannot express them (FR-004 field-level errors name the
offending `path`, e.g. `operations[2].asset`):

1. **Asset existence**: every `operation.asset` MUST resolve to an existing file
   under `assets/` (else `ValidationError`, FR-004; api.md 422 example).
2. **Asset/type compatibility**: `engrave-raster` ⇒ raster asset; `cut`/`trace`/
   `engrave-vector-fill` ⇒ vector asset (§3.1, §4).
3. **No traversal / zip-slip**: `asset` (and any uploaded entry) MUST NOT escape
   the project dir — no leading `/`, no `..`, no `\`, no NUL (FR-005). Structural
   part is in `assetRef`'s pattern; full normalization check is in the loader.
4. **Bounds (soft-limit)**: after scale→rotate→translate, **all** emitted
   geometry MUST lie within `[0,bedX]×[0,bedY]` (and Z within `[0,bedZ]`).
   Out-of-bounds ⇒ `RenderError` in `error` mode (default), or clamp + warn in
   `clamp` mode (FR-013). Jog/center targets are likewise clamped (FR-026).
5. **Power range**: `settings.power` (and `maxPower`) ∈ `[0,100]`; converts to
   `S = round(power/100 * machine.spindleMax)`; `maxPower ≥ power` recommended
   (validator warning) for raster.
6. **Speed/passes**: `speed > 0`; `passes ∈ [1,1000]` integer.
7. **Units**: `machine.units == "mm"` (v1); engine emits `G21`.
8. **schemaVersion match**: manifest `schemaVersion` MUST equal a version the
   engine understands (`1`); otherwise migrate or reject (Principle II).
9. **Upload limits**: per-asset and per-bundle byte caps and MIME allow-list
   (`image/png`, `image/jpeg`, `image/svg+xml`, `application/zip` bundle wrapper
   only) enforced at upload (FR-005, config IC-006).
10. **SVG safety**: SVG is parsed as untrusted XML — no script/entity/external-ref
    expansion, ever (FR-005, research §6).
