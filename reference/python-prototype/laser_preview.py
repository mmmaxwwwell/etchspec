#!/usr/bin/env python3
"""laser-preview — render a G-code program so you can see it before burning.

Always writes a PNG (works headless / over SSH). With --view it also opens an
interactive matplotlib window (needs a display, e.g. enceladus under Hyprland).

  laser-preview job.gcode                 # writes job.png next to job.gcode
  laser-preview job.gcode -o /tmp/x.png   # explicit output
  laser-preview job.gcode --view          # PNG + interactive window

Engrave moves are shaded by power, cut moves drawn solid, travels drawn as
light dashed lines. The bounding box, overall size, and an estimated run time
are annotated.
"""

from __future__ import annotations

import argparse
import os
import sys

import matplotlib
from laser_common import (fmt_hms, load_machine, parse_gcode)


def render(parsed, machine, out_png: str | None, view: bool,
           title: str = "laser job"):
    # choose backend: headless Agg unless we actually want a window
    if not view:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection

    fig, ax = plt.subplots(figsize=(8, 8 * machine.bed_y / machine.bed_x))

    travels, cuts, cut_colors = [], [], []
    for s in parsed.segments:
        if s.rapid or s.power <= 0:
            travels.append([(s.x0, s.y0), (s.x1, s.y1)])
        else:
            cuts.append([(s.x0, s.y0), (s.x1, s.y1)])
            # darker = more power
            shade = 1.0 - 0.85 * s.power
            cut_colors.append((shade, shade, shade))

    if travels:
        ax.add_collection(LineCollection(
            travels, colors="#3ba0ff", linewidths=0.4,
            linestyles="dashed", alpha=0.5))
    if cuts:
        ax.add_collection(LineCollection(
            cuts, colors=cut_colors, linewidths=0.8))

    # bed outline + bbox
    ax.add_patch(plt.Rectangle((0, 0), machine.bed_x, machine.bed_y,
                               fill=False, edgecolor="#bbbbbb", linewidth=1))
    x0, y0, x1, y1 = parsed.bbox
    if (x1 - x0) > 0 or (y1 - y0) > 0:
        ax.add_patch(plt.Rectangle((x0, y0), x1 - x0, y1 - y0, fill=False,
                                   edgecolor="#ff5c5c", linewidth=0.8,
                                   linestyle="dotted"))

    ax.set_xlim(-5, machine.bed_x + 5)
    ax.set_ylim(-5, machine.bed_y + 5)
    ax.set_aspect("equal")
    ax.set_xlabel("X (mm)")
    ax.set_ylabel("Y (mm)")

    w, h = x1 - x0, y1 - y0
    secs = parsed.estimate_seconds()
    n_cut = len(cuts)
    ax.set_title(f"{title}\n"
                 f"size {w:.1f} x {h:.1f} mm  |  "
                 f"bbox X[{x0:.1f},{x1:.1f}] Y[{y0:.1f},{y1:.1f}]  |  "
                 f"~{fmt_hms(secs)}  |  {n_cut} burn moves",
                 fontsize=9)

    fig.tight_layout()
    if out_png:
        fig.savefig(out_png, dpi=130)
        print(f"wrote {out_png}  "
              f"(size {w:.1f}x{h:.1f} mm, ~{fmt_hms(secs)})")
    if view:
        plt.show()
    else:
        import matplotlib.pyplot as _plt
        _plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Preview a laser G-code program.")
    ap.add_argument("gcode", help="path to a .gcode/.nc file")
    ap.add_argument("-o", "--output", help="PNG output path "
                    "(default: alongside the gcode)")
    ap.add_argument("--view", action="store_true",
                    help="also open an interactive window (needs a display)")
    ap.add_argument("--no-png", action="store_true",
                    help="skip writing the PNG (only useful with --view)")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.gcode):
        print(f"error: no such file: {args.gcode}", file=sys.stderr)
        return 1

    machine = load_machine()
    with open(args.gcode) as fh:
        parsed = parse_gcode(fh.read(), spindle_max=machine.spindle_max)

    if not parsed.segments:
        print("warning: no motion found in program", file=sys.stderr)

    out_png = None
    if not args.no_png:
        out_png = args.output or (os.path.splitext(args.gcode)[0] + ".png")

    render(parsed, machine, out_png, args.view,
           title=os.path.basename(args.gcode))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
