# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=2,<3", "opencv-python-headless>=4.10,<6"]
# ///
"""Screen Bambu Studio paths for model starts, slender supports and trapped support."""

import argparse
import hashlib
import json
import math
import re
import sys
import zipfile
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

MODEL = {
    "Outer wall",
    "Inner wall",
    "Overhang wall",
    "Sparse infill",
    "Internal solid infill",
    "Top surface",
    "Bottom surface",
    "Bridge",
    "Internal bridge",
    "Gap infill",
    "Floating vertical shell",
    "Ironing",
}
AUX = {"Custom", "Skirt", "Brim", "Prime tower", "Wipe tower", "Flush"}
FIELDS = {
    "printer_model",
    "nozzle_diameter",
    "curr_bed_type",
    "filament_type",
    "support_top_z_distance",
    "support_style",
    "support_type",
    "print_sequence",
}
WORD = re.compile(r"([XYEIJ])([-+]?[0-9.]+)")
LOOKBACK_MM = 1.0
# Review prompts from the hanging-bin comparison, not material limits.
NARROW_MM = 4.0
RISE_MM = 20.0


@contextmanager
def open_plate(path, plate):
    if path.suffix.lower() == ".gcode":
        if plate is not None:
            raise ValueError("--plate applies only to sliced archives")
        with path.open("rb") as stream:
            yield stream, None
    else:
        with zipfile.ZipFile(path) as archive:
            names = [
                n
                for n in archive.namelist()
                if re.fullmatch(r"Metadata/plate_\d+\.gcode", n)
            ]
            if not names:
                raise ValueError("No plate G-code. Export a sliced plate from Studio.")
            if len(names) > 1 and plate is None:
                raise ValueError(f"Select --plate from {names}")
            name = names[0] if plate is None else f"Metadata/plate_{plate}.gcode"
            if names.count(name) != 1:
                raise ValueError(f"Missing or duplicate {name}")
            with archive.open(name) as stream:
                yield stream, name


@dataclass
class Layer:
    number: int
    z: float = 0
    height: float = 0
    model: list = field(default_factory=list)
    supports: list = field(default_factory=list)


def arc(start, end, words, clockwise):
    if not ("I" in words or "J" in words):
        raise ValueError("Expected I/J center offsets on XY arc")
    cx, cy = start[0] + words.get("I", 0), start[1] + words.get("J", 0)
    r = math.dist(start, (cx, cy))
    if not 0 < r < 1e6 or abs(math.dist(end, (cx, cy)) - r) > 0.1:
        raise ValueError("Invalid arc radius")
    a = math.atan2(start[1] - cy, start[0] - cx)
    b = math.atan2(end[1] - cy, end[0] - cx)
    sign = -1 if clockwise else 1
    sweep = sign * (((b - a) * sign) % math.tau or math.tau)
    # Chord error at most 0.005 mm, below the raster resolution.
    steps = math.ceil(abs(sweep) / (2 * math.acos(1 - min(0.005 / r, 1))))
    points = [start]
    for k in range(1, steps):
        angle = a + sweep * k / steps
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points + [end]


def layers(stream, info):
    digest = hashlib.sha256()
    layer = None
    x = y = width = role = expected = None
    relative_e = False
    absolute_xy = True
    for raw in stream:
        digest.update(raw)
        line = raw.decode("utf-8", errors="replace").strip()
        if line.startswith(";"):
            if line == "; CHANGE_LAYER":
                if layer:
                    yield layer
                layer = Layer(layer.number + 1 if layer else 1)
            elif layer and line.startswith("; layer num/total_layer_count:"):
                number, total = map(int, line.split(":")[1].split("/"))
                if number != layer.number or (
                    expected is not None and total != expected
                ):
                    raise ValueError("Inconsistent Bambu layer numbering")
                expected = total
            elif line.startswith("; total layer number:"):
                expected = int(line.split(":")[1])
            elif line.startswith("; BambuStudio "):
                info["studio"] = line.split()[2]
            elif line.startswith("; LINE_WIDTH:"):
                width = float(line.split(":")[1])
            elif layer is None:
                key, _, val = line[2:].partition(" = ")
                if key in FIELDS:
                    info["profile"][key] = val
                    if key == "print_sequence" and val != "by layer":
                        raise ValueError("Only by-layer plates are supported")
            elif line.startswith("; Z_HEIGHT:"):
                layer.z = float(line.split(":")[1])
            elif line.startswith("; LAYER_HEIGHT:"):
                layer.height = float(line.split(":")[1])
            elif line.startswith("; FEATURE:"):
                role = line.split(":", 1)[1].strip()
            continue
        code = line.partition(";")[0].strip()
        cmd = code.partition(" ")[0]
        if cmd in ("M82", "M83"):
            relative_e = cmd == "M83"
        elif cmd in ("G90", "G91"):
            absolute_xy = cmd == "G90"
        elif cmd in ("G20", "G18", "G19") or (
            layer and cmd == "G92" and ("X" in code or "Y" in code)
        ):
            raise ValueError(f"Unsupported coordinate mode {cmd}")
        elif layer and cmd in ("G0", "G1", "G2", "G3"):
            words = {a: float(b) for a, b in WORD.findall(code)}
            start = x, y
            x, y = words.get("X", x), words.get("Y", y)
            if not absolute_xy:
                raise ValueError("Expected absolute XY")
            if "E" not in words or not any(k in words for k in "XYIJ"):
                continue
            if not relative_e:
                raise ValueError("Expected M83 relative extrusion")
            if words["E"] <= 0:
                continue
            if role in AUX:
                if role == "Brim":
                    info["brim_moves"] += 1
                continue
            if None in start or not width or not 0 < width <= 5:
                raise ValueError(
                    f"Layer {layer.number} requires M83, starting XY and LINE_WIDTH"
                )
            if cmd in ("G2", "G3"):
                points = arc(start, (x, y), words, cmd == "G2")
            elif start == (x, y):
                continue
            else:
                points = [start, (x, y)]
            if role in MODEL:
                layer.model.append((points, width, 1))
            elif role in ("Support", "Support transition", "Support interface"):
                layer.supports.append(
                    (points, width, 2 if role == "Support interface" else 1)
                )
            else:
                raise ValueError(
                    f"Unrecognized deposited feature {role!r} at layer {layer.number}"
                )
    if not layer or (expected is not None and layer.number != expected):
        raise ValueError("Missing or incomplete Bambu Studio layer sequence")
    info["sha256"] = digest.hexdigest()
    yield layer


@dataclass
class Patch:
    x: int
    y: int
    pixels: np.ndarray

    def sample(self, other):
        """Return other values under this mask, using global pixel coordinates."""
        dx, dy = other.x - self.x, other.y - self.y
        a, b = max(dx, 0), max(dy, 0)
        c = min(self.pixels.shape[1], dx + other.pixels.shape[1])
        d = min(self.pixels.shape[0], dy + other.pixels.shape[0])
        if a >= c or b >= d:
            return np.empty(0, dtype=other.pixels.dtype)
        return other.pixels[b - dy : d - dy, a - dx : c - dx][self.pixels[b:d, a:c]]


def raster(paths, scale):
    # Keep only the active XY rectangle. Group adjacent lines of identical width.
    groups = []
    for points, width, kind in paths:
        thickness = max(1, round(width * scale) - 1)
        if (
            groups
            and groups[-1][:2] == (kind, thickness)
            and groups[-1][2][-1] == points[0]
        ):
            groups[-1][2].extend(points[1:])
        else:
            groups.append((kind, thickness, list(points)))
    xy = np.asarray([p for _, _, points in groups for p in points])
    if not np.isfinite(xy).all() or np.abs(xy).max() > 1000:
        raise ValueError("Unexpected toolpath coordinates")
    pad = max(t for _, t, _ in groups) + 2
    origin = np.floor(xy.min(axis=0) * scale).astype(int) - pad
    size = np.ceil(xy.max(axis=0) * scale).astype(int) - origin + pad
    if size.max() > 410 * scale or size.prod() > 60_000_000:
        raise ValueError("Large raster. Reduce --scale or check plate coordinates.")
    image = np.zeros(tuple(size[::-1]), np.uint8)
    xy = np.rint((xy * scale - origin) * 16).astype(np.int32)
    pos = 0
    for kind, t, points in groups:
        cv2.polylines(image, [xy[pos : pos + len(points)]], False, kind, t, shift=4)
        pos += len(points)
    return Patch(int(origin[0]), int(origin[1]), image)


def backing(patch, history, underside, count):
    for number, z, support in reversed(history):
        values = patch.sample(support)
        covered = np.count_nonzero(values)
        if covered:
            return {
                "layer": number,
                "gap_mm": round(underside - z, 4),
                "overlap_pct": round(100 * covered / count, 1),
                "interface_pct": round(100 * np.count_nonzero(values == 2) / count, 1),
            }
    return None


class SupportCheck:
    """Follow overlapping narrow support footprints up the build, including interfaces."""

    def __init__(self, scale):
        self.scale = scale
        self.previous = None
        self.z = None
        self.runs = {}
        self.events = {}

    def update(self, layer, support):
        bottom = layer.z - layer.height
        continuing = self.previous is not None and abs(bottom - self.z) < 0.002
        num, labels, stats, centers = cv2.connectedComponentsWithStats(support.pixels)
        runs = {}
        for i in range(1, num):
            x, y, w, h, _ = map(int, stats[i])
            mask = labels[y : y + h, x : x + w] == i
            # A rotated box catches thin diagonal runs. Include a pixel for
            # the two outer half pixels omitted by the center-to-center span.
            contours, _ = cv2.findContours(
                mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            sides = cv2.minAreaRect(np.concatenate(contours))[1]
            width = (min(sides) + 1) / self.scale
            if width > NARROW_MM:
                continue
            parents = []
            if continuing:
                patch = Patch(support.x + x, support.y + y, mask)
                parents = [
                    self.runs[j]
                    for j in np.unique(patch.sample(self.previous))
                    if j in self.runs
                ]
            if parents:
                # At a merge continue the longest run. At a split keep the
                # highest descendant per origin instead of repeating alerts.
                run = min(parents, key=lambda r: r["start"]).copy()
            else:
                cx, cy = centers[i]
                run = {
                    "component": i,
                    "start": layer.number,
                    "bottom_mm": bottom,
                    "xy_mm": [
                        round((support.x + cx) / self.scale, 3),
                        round((support.y + cy) / self.scale, 3),
                    ],
                    "first_width_mm": round(width, 3),
                    "max_width_mm": 0,
                }
            run["max_width_mm"] = max(run["max_width_mm"], round(width, 3))
            runs[i] = run
            rise = layer.z - run["bottom_mm"]
            if rise >= RISE_MM - 1e-5:
                key = run["start"], run["component"]
                self.events[key] = dict(
                    run,
                    bottom_mm=round(run["bottom_mm"], 4),
                    last=layer.number,
                    top_mm=round(layer.z, 4),
                    rise_mm=round(rise, 4),
                )
        self.previous = Patch(support.x, support.y, labels)
        self.runs = runs
        self.z = layer.z


class RemovalCheck:
    """Sample vertical model/support/model stacks in narrow slots."""

    def __init__(self, scale):
        self.step = round(scale / 5)
        self.pitch = self.step / scale
        self.offset = math.ceil(40 / self.pitch)
        shape = (math.ceil(450 / self.pitch),) * 2
        self.floor = np.zeros(shape, np.float32)
        self.first = np.zeros(shape, np.int32)
        self.last = np.zeros(shape, np.int32)
        self.events = []

    def indices(self, patch):
        dy, dx = -patch.y % self.step, -patch.x % self.step
        y, x = np.nonzero(patch.pixels[dy :: self.step, dx :: self.step])
        y += self.offset + (patch.y + dy) // self.step
        x += self.offset + (patch.x + dx) // self.step
        if y.size and (
            min(y.min(), x.min()) < 0 or max(y.max(), x.max()) >= len(self.floor)
        ):
            raise ValueError("Outside removal check grid (-40 to 410 mm)")
        return y, x

    def update(self, layer, model, support):
        if model:
            pos = self.indices(model)
            first = self.first[pos]
            gap = layer.z - layer.height - self.floor[pos]
            hit = (first > 0) & (gap > 0) & (gap <= 3.0001)
            if hit.any():
                k = np.flatnonzero(hit)[np.argmin(gap[hit])]
                self.events.append(
                    {
                        "roof_layer": layer.number,
                        "support_layers": [
                            int(first[hit].min()),
                            int(self.last[pos][hit].max()),
                        ],
                        "min_slot_mm": round(float(gap[k]), 3),
                        "projected_mm2": round(float(hit.sum()) * self.pitch**2, 3),
                        "sample_xy_mm": [
                            round((int(axis[k]) - self.offset) * self.pitch, 3)
                            for axis in reversed(pos)
                        ],
                    }
                )
            self.floor[pos] = layer.z
            self.first[pos] = 0
        if support:
            pos = self.indices(support)
            mark = (self.floor[pos] > 0) & (self.floor[pos] < layer.z - 0.001)
            pos = tuple(axis[mark] for axis in pos)
            self.first[pos] = np.where(self.first[pos], self.first[pos], layer.number)
            self.last[pos] = layer.number


def analyze(stream, scale=20, small=1.0, long=10):
    info = {
        "profile": {},
        "brim_moves": 0,
        "pixels_per_mm": scale,
        "small_mm2": small,
        "long_layers": long,
        "support_lookback_mm": LOOKBACK_MM,
        "starts": [],
    }
    starts = info["starts"]
    removal = RemovalCheck(scale)
    stability = SupportCheck(scale)
    info["support_review_limits_mm"] = {"max_width": NARROW_MM, "min_rise": RISE_MM}
    info["slot_grid_mm"] = removal.pitch
    info["removal_checks"] = removal.events
    prev = None
    prev_roots = {}
    prev_z = 0.0
    history = deque()
    support_last = None
    prior_z = 0
    for layer in layers(stream, info):
        n = layer.number
        if not (prior_z < layer.z < math.inf and 0 < layer.height <= layer.z + 0.001):
            raise ValueError(f"Invalid or non-increasing layer heights at {n}")
        prior_z = layer.z
        bottom = layer.z - layer.height
        while history and bottom - history[0][1] > LOOKBACK_MM + 0.0001:
            history.popleft()
        support = raster(layer.supports, scale) if layer.supports else None
        if support:
            support_last = n
            stability.update(layer, support)
        if n == 1:
            info["base_support_mm2"] = (
                round(np.count_nonzero(support.pixels) / scale**2, 2) if support else 0
            )
            info["base_support_components"] = (
                cv2.connectedComponents(support.pixels)[0] - 1 if support else 0
            )
        current = None
        if layer.model:
            current = raster(layer.model, scale)
            num, labels, stats, centers = cv2.connectedComponentsWithStats(
                current.pixels
            )
            roots = {}
            for i in range(1, num):
                x, y, w, h, area = map(int, stats[i])
                patch = Patch(
                    current.x + x, current.y + y, labels[y : y + h, x : x + w] == i
                )
                parents = set()
                if prev and abs(bottom - prev_z) < 0.002:
                    under = patch.sample(prev)
                    parents = set(np.unique(under)) - {0}
                if not parents:
                    sid = len(starts)
                    cx, cy = centers[i]
                    starts.append(
                        {
                            "start": n,
                            "z_mm": round(layer.z, 4),
                            "xy_mm": [
                                round((current.x + cx) / scale, 3),
                                round((current.y + cy) / scale, 3),
                            ],
                            "first_mm2": round(area / scale**2, 4),
                            "backing": backing(patch, history, bottom, area),
                            "bed": abs(bottom) < 0.002,
                            "join": None,
                            "last": n,
                        }
                    )
                    roots[i] = {sid}
                else:
                    ids = set().union(*(prev_roots[j] for j in parents))
                    # A new branch can split. Follow all descendants until one
                    # shares a footprint with a component of earlier origin.
                    oldest = min(starts[j]["start"] for j in ids)
                    roots[i] = set()
                    for j in ids:
                        s = starts[j]
                        if s["start"] > oldest:
                            if s["join"] is None:
                                s["join"] = n
                        else:
                            s["last"] = n
                            roots[i].add(j)
            prev = Patch(current.x, current.y, labels)
            prev_roots = roots
            prev_z = layer.z
        removal.update(layer, current, support)
        if support:
            history.append((n, layer.z, support))
    if not starts:
        raise ValueError("No model extrusions detected")
    info.update(layers=n, last_support_layer=support_last)
    for s in starts:
        if s["bed"]:
            s["flags"] = []
            continue
        s["isolated_layers"] = (s["join"] or s["last"] + 1) - s["start"]
        flags = []
        if not s["backing"]:
            flags.append("no_recent_backing")
        elif s["backing"]["gap_mm"] < -0.001:
            flags.append("check_z_overlap")
        if s["first_mm2"] <= small:
            flags.append("small_start")
        if s["isolated_layers"] >= long:
            flags.append("long_isolation")
        if s["join"] is None:
            flags.append("no_older_join")
        s["flags"] = flags
    info["elevated_starts"] = sum(not s["bed"] for s in starts)
    info["slender_supports"] = sorted(
        stability.events.values(), key=lambda event: event["start"]
    )
    info["flagged_layers"] = sorted(
        {s["start"] for s in starts if s["flags"]}
        | {event["start"] for event in info["slender_supports"]}
        | {event["roof_layer"] for event in removal.events}
    )
    return info


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--plate", type=int)
    p.add_argument(
        "--scale", type=int, choices=range(10, 51), metavar="10..50", default=20
    )
    p.add_argument(
        "--small", type=float, default=1.0, help="small patch threshold in mm²"
    )
    p.add_argument(
        "--long", type=int, default=10, help="long isolation threshold in layers"
    )
    p.add_argument(
        "--fail-on-review",
        action="store_true",
        help="exit 2 after reporting flagged layers for preprint review",
    )
    args = p.parse_args(argv)
    if not 0 < args.small < math.inf or args.long < 1:
        p.error("thresholds must be positive and finite")
    cv2.setNumThreads(1)
    try:
        with open_plate(args.file, args.plate) as (stream, name):
            report = analyze(stream, args.scale, args.small, args.long)
            report["member"] = name
    except (ValueError, OverflowError, OSError, zipfile.BadZipFile, cv2.error) as e:
        print(f"Analysis incomplete: {e}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, allow_nan=False))
    if args.fail_on_review and report["flagged_layers"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
