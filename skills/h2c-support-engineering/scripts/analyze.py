# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=2,<3", "opencv-python-headless>=4.10,<6"]
# ///
"""Screen Bambu Studio paths for model starts, slender supports and trapped support."""

import argparse
import hashlib
import io
import itertools
import json
import math
import re
import sys
import tempfile
import zipfile
from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property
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
    # Capture only relevant Studio header settings. Keep per-tool values
    # and automatic selectors verbatim, including zero and negative sentinels.
    "layer_height",
    "enable_support",
    "support_on_build_plate_only",
    "support_threshold_angle",
    "support_critical_regions_only",
    "support_remove_small_overhang",
    "bridge_no_support",
    "bridge_speed",
    "independent_support_layer_height",
    "support_top_z_distance",
    "support_bottom_z_distance",
    "support_object_xy_distance",
    "support_interface_top_layers",
    "support_interface_bottom_layers",
    "support_interface_spacing",
    "support_bottom_interface_spacing",
    "support_interface_pattern",
    "support_interface_speed",
    "support_base_pattern_spacing",
    "support_expansion",
    "support_filament",
    "support_interface_filament",
    "tree_support_branch_angle",
    "tree_support_branch_diameter",
    "tree_support_branch_diameter_angle",
    "tree_support_branch_distance",
    "tree_support_tip_diameter",
    "tree_support_wall_count",
    "support_style",
    "support_type",
    "print_sequence",
}
MOVE = re.compile(r"G1 X([-+0-9.]+) Y([-+0-9.]+) E([-+0-9.]+)")
WORD = re.compile(r"([XYEIJZFPS])([-+]?[0-9.]+)")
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
            with io.BufferedReader(archive.open(name), 1 << 20) as stream:
                yield stream, name


@dataclass
class Layer:
    number: int
    z: float = 0
    height: float = 0
    model: list = field(default_factory=list)
    bridges: list = field(default_factory=list)
    travel: list = field(default_factory=list)
    strokes: list = field(default_factory=list)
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


def finish_hash(stream, digest):
    for block in iter(lambda: stream.read(1 << 20), b""):
        digest.update(block)
    return digest.hexdigest()


def layers(stream, info, stop_after=None):
    digest = hashlib.sha256()
    layer = None
    z = None
    z_offset = elapsed = 0.0
    feed = temperature = fan = None
    new_stroke = True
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
                    if layer.number == stop_after:
                        # Preview has its tiles. Still verify the entire G-code.
                        info["sha256"] = finish_hash(stream, digest)
                        return
                layer = Layer(layer.number + 1 if layer else 1)
            elif layer and line.startswith("; layer num/total_layer_count:"):
                number, total = map(int, line.split(":")[1].split("/"))
                if number != layer.number or (
                    expected is not None and total != expected
                ):
                    raise ValueError("Inconsistent Bambu layer numbering")
                expected = total
            elif layer is None and line.startswith("; total filament weight [g]"):
                mass = sum(map(float, line.partition(":")[2].split(",")))
                if not 0 <= mass < math.inf:
                    raise ValueError("Invalid filament weight")
                info["grams"] = round(mass, 3)
            elif layer is None and "total estimated time:" in line:
                parts = re.findall(
                    r"(\d+)\s*([dhms])", line.split("total estimated time:")[1]
                )
                if parts:
                    info["seconds"] = sum(
                        int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
                        for n, unit in parts
                    )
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
                # Studio repeats this annotation for individual features.
                height = float(line.split(":")[1])
                if not 0 < height < math.inf:
                    raise ValueError("Invalid layer height")
                if not layer.height:
                    layer.height = height
                elif abs(height - layer.height) > 1e-5:
                    info.setdefault("feature_height_layers", set()).add(layer.number)
            elif line.startswith("; FEATURE:"):
                role = line.split(":", 1)[1].strip()
            continue
        code = line.partition(";")[0].strip()
        cmd = code.partition(" ")[0]
        if layer and cmd in ("G0", "G1", "G2", "G3"):
            start = x, y
            old_z = z
            if not absolute_xy:
                raise ValueError("Expected absolute XY")
            # Most Studio moves have exactly these three fields.
            match = MOVE.fullmatch(code)
            if match:
                x, y, e = map(float, match.groups())
            else:
                words = {a: float(b) for a, b in WORD.findall(code)}
                if "F" in words:
                    feed = words["F"] / 60 if words["F"] > 0 else None
                if "Z" in words:
                    z = words["Z"] + z_offset if z_offset is not None else None
                x, y = words.get("X", x), words.get("Y", y)
                e = words.get("E", 0)
                if words.keys().isdisjoint("XYIJ"):
                    continue
            if not relative_e and (match or "E" in words):
                raise ValueError("Expected M83 relative extrusion")
            began = elapsed
            if feed and None not in start:
                elapsed += math.dist(start, (x, y)) / feed
            if e <= 0:
                new_stroke = True
            if e == 0:
                if (
                    cmd in ("G0", "G1")
                    and None not in start
                    and start != (x, y)
                    and old_z is not None
                    and math.dist(start, (x, y)) <= 1000
                ):
                    layer.travel.append(
                        (*start, x, y, old_z, z, len(layer.model), began, elapsed)
                    )
                continue
            if e < 0:
                continue
            if role in AUX:
                new_stroke = True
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
                if new_stroke or not layer.strokes or layer.strokes[-1][1] != role:
                    layer.strokes.append(
                        (
                            len(layer.model),
                            role,
                            began if feed else None,
                            feed,
                            temperature,
                            fan,
                        )
                    )
                new_stroke = False
                layer.model.append((points, width, 1))
                if role in ("Bridge", "Internal bridge"):
                    layer.bridges.append(points)
            elif role in ("Support", "Support transition", "Support interface"):
                new_stroke = True
                layer.supports.append(
                    (points, width, 2 if role == "Support interface" else 1)
                )
            else:
                raise ValueError(
                    f"Unrecognized deposited feature {role!r} at layer {layer.number}"
                )
        elif cmd.startswith("T") and cmd[1:].isdigit():
            temperature = None
        elif cmd in ("M104", "M109", "M106", "M107"):
            settings = dict(WORD.findall(code))
            if cmd in ("M104", "M109"):
                temperature = float(settings["S"]) if "S" in settings else None
            elif settings.get("P", "1") == "1":
                fan = 0 if cmd == "M107" else float(settings.get("S", 255))
        elif cmd in ("M82", "M83"):
            relative_e = cmd == "M83"
        elif cmd in ("G90", "G91"):
            absolute_xy = cmd == "G90"
        elif cmd in ("G20", "G18", "G19") or (
            layer and cmd == "G92" and ("X" in code or "Y" in code)
        ):
            raise ValueError(f"Unsupported coordinate mode {cmd}")
        elif layer and cmd == "G92" and "Z" in code:
            # The nozzle stays put. Future absolute Z uses the new origin.
            reset = dict(WORD.findall(code)).get("Z")
            z_offset = z - float(reset) if z is not None and reset is not None else None
    if not layer or (expected is not None and layer.number != expected):
        raise ValueError("Missing or incomplete Bambu Studio layer sequence")
    info["feature_height_layers"] = sorted(info.get("feature_height_layers", ()))
    info["sha256"] = digest.hexdigest()
    yield layer


@dataclass
class Patch:
    x: int
    y: int
    pixels: np.ndarray

    def component(self, labels, stats, i):
        x, y, w, h, area = map(int, stats[i])
        return Patch(self.x + x, self.y + y, labels[y : y + h, x : x + w] == i), area

    @cached_property
    def expanded(self):
        return cv2.dilate(self.pixels, None)

    def interior(self, scale):
        """Pick the pixel farthest from the edge, even for a hollow island."""
        padded = np.pad(self.pixels.view(np.uint8), 1)
        distance = cv2.distanceTransform(padded, cv2.DIST_L2, 3)
        x, y = cv2.minMaxLoc(distance)[3]
        return [(self.x + x - 1) / scale, (self.y + y - 1) / scale]

    def sample(self, other):
        """Return other values under this mask, using global pixel coordinates."""
        dx, dy = other.x - self.x, other.y - self.y
        a, b = max(dx, 0), max(dy, 0)
        c = min(self.pixels.shape[1], dx + other.pixels.shape[1])
        d = min(self.pixels.shape[0], dy + other.pixels.shape[0])
        if a >= c or b >= d:
            return np.empty(0, dtype=other.pixels.dtype)
        return other.pixels[b - dy : d - dy, a - dx : c - dx][self.pixels[b:d, a:c]]


def raster(paths, scale, center=None):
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
    if center is not None:
        size = np.array([480, 480])
        origin = np.rint(np.array(center) * scale).astype(int) - size // 2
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


@dataclass
class Branch:
    # Descendants share the origin's extrema, but each has its own previous section.
    run: dict
    area: float
    junction: float


def section(patch, scale):
    """Weak principal second moment of the deposited pixels, including pixel interiors."""
    m = cv2.moments(patch.pixels.view(np.uint8), binaryImage=True)
    a, b = m["mu20"], m["mu02"]
    return ((a + b - math.hypot(a - b, 2 * m["mu11"])) / 2 + m["m00"] / 12) / scale**4


@dataclass
class Footing:
    layer: int
    bottom: float
    area: float
    width: float
    xy: list
    kind: str
    peak: dict = field(default_factory=dict)
    last_seen: int = 0
    shared: bool = False
    max_ratio: float = 0
    max_layer: int = 0

    def assess(self, layer, patch, scale, width, xy, brace):
        if self.last_seen == layer.number:
            self.shared = True
        self.last_seen = layer.number
        length = layer.z - brace
        if length < RISE_MM - 1e-5 or length < 3 * width:
            return
        # The tallest qualifying section need not be the most flexible.
        ratio = (layer.z - self.bottom) / self.width
        if ratio > self.max_ratio:
            self.max_ratio, self.max_layer = ratio, layer.number
        inertia = section(patch, scale)
        flex = length**3 / (3 * inertia)
        if flex <= self.peak.get("flex_index", 0):
            return
        self.peak = {
            "layer": layer.number,
            "xy_mm": xy,
            "foundation": self.kind,
            "base_layer": self.layer,
            "base_mm2": self.area,
            "base_xy_mm": self.xy,
            "base_width_mm": round(self.width, 3),
            "offset_mm": round(math.dist(self.xy, xy), 3),
            "unbraced_mm": round(length, 3),
            "width_mm": round(width, 3),
            "weak_I_mm4": round(inertia, 6),
            "flex_index": round(flex, 3),
            "buckling_index": round(length**2 / inertia, 3),
            "rise_over_base_width": round(ratio, 3),
        }


class SupportCheck:
    """Follow overlapping narrow support footprints up the build, including interfaces."""

    def __init__(self, scale):
        self.scale = scale
        self.previous = None
        self.z = None
        self.feet = {}
        self.foundations = []
        self.runs = {}
        self.events = {}

    def update(self, layer, support, model=None, model_z=0):
        bottom = layer.z - layer.height
        continuing = self.previous is not None and abs(bottom - self.z) < 0.002
        num, labels, stats, centers = cv2.connectedComponentsWithStats(support.pixels)
        runs = {}
        feet = {}
        for i in range(1, num):
            patch, pixels = support.component(labels, stats, i)
            area = round(pixels / self.scale**2, 4)
            # A rotated box catches thin diagonal runs. Include a pixel for
            # the two outer half pixels omitted by the center-to-center span.
            contours, _ = cv2.findContours(
                patch.pixels.view(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            sides = cv2.minAreaRect(np.concatenate(contours))[1]
            width = (min(sides) + 1) / self.scale
            parent_ids = ()
            parents = []
            junction = False
            if continuing:
                under = patch.sample(self.previous)
                counts = np.bincount(under)
                if counts.size:
                    counts[0] = 0
                parent_ids = np.flatnonzero(counts)
                junction = len(parent_ids) > 1
                parents = [self.runs[j] for j in parent_ids if j in self.runs]
            xy = [
                round(float(v) / self.scale, 3)
                for v in centers[i] + (support.x, support.y)
            ]
            if len(parent_ids):
                foot, brace = self.feet[counts.argmax()]
                if junction:
                    brace = bottom
            else:
                kind = "bed" if abs(bottom) < 0.002 else "elevated"
                foot = Footing(layer.number, bottom, area, width, xy, kind)
                self.foundations.append(foot)
                brace = bottom
            feet[i] = foot, brace
            foot.assess(layer, patch, self.scale, width, xy, brace)
            if width > NARROW_MM:
                continue
            if parents:
                parent = min(
                    parents,
                    key=lambda b: (
                        b.run["start"],
                        b.run["component"],
                        -b.area,
                        b.junction,
                    ),
                )
                run = parent.run
                last_junction = parent.junction
                drop = round(100 * (1 - area / parent.area), 1)
                if drop > run["largest_drop_pct"]:
                    run.update(largest_drop_pct=drop, drop_layer=layer.number)
                overlap_pct = round(100 * np.count_nonzero(under) / pixels, 2)
                if overlap_pct < run["min_overlap_pct"]:
                    run.update(min_overlap_pct=overlap_pct, overlap_layer=layer.number)
                run["max_offset_mm"] = max(
                    run["max_offset_mm"], round(math.dist(xy, run["xy_mm"]), 3)
                )
            else:
                last_junction = round(bottom, 4)
                overlap = np.count_nonzero(under) if continuing else 0
                run = {
                    "component": i,
                    "start": layer.number,
                    "bottom_mm": bottom,
                    "xy_mm": xy,
                    "min_overlap_pct": 100.0,
                    "max_offset_mm": 0,
                    "first_width_mm": round(width, 3),
                    "max_width_mm": 0,
                    "first_area_mm2": area,
                    "base_support_overlap_mm2": round(overlap / self.scale**2, 4),
                    "base_model_projection_mm2": round(
                        np.count_nonzero(patch.sample(model)) / self.scale**2, 4
                    )
                    if model and -0.001 <= bottom - model_z <= LOOKBACK_MM
                    else None,
                    "max_between_junctions_mm": 0,
                    "min_area_mm2": area,
                    "min_width_mm": width,
                    "largest_drop_pct": 0,
                    "neck_layer": layer.number,
                }
            if junction:
                last_junction = round(bottom, 4)
            run["max_between_junctions_mm"] = max(
                run["max_between_junctions_mm"],
                round(layer.z - last_junction, 4),
            )
            run["max_width_mm"] = max(run["max_width_mm"], round(width, 3))
            if area < run["min_area_mm2"]:
                run.update(min_area_mm2=area, neck_layer=layer.number)
            run["min_width_mm"] = min(width, run["min_width_mm"])
            runs[i] = Branch(run, area, last_junction)
            rise = layer.z - run["bottom_mm"]
            if rise >= RISE_MM - 1e-5:
                key = run["start"], run["component"]
                # For equally high tips report the smaller final section.
                prior = self.events.get(key)
                if prior and prior["last"] == layer.number:
                    area, last_junction = min(
                        (area, last_junction),
                        (prior["last_area_mm2"], prior["last_junction_mm"]),
                    )
                self.events[key] = dict(
                    run,
                    last_area_mm2=area,
                    last_junction_mm=last_junction,
                    bottom_mm=round(run["bottom_mm"], 4),
                    last=layer.number,
                    top_mm=round(layer.z, 4),
                    rise_mm=round(rise, 4),
                    min_width_mm=round(run["min_width_mm"], 3),
                    rise_to_width=round(rise / run["min_width_mm"], 2),
                )
        self.previous = Patch(support.x, support.y, labels)
        self.feet = feet
        self.runs = runs
        self.z = layer.z
        return num - 1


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
        self.walls = {}

    def access(self, n, y, x):
        """Test a point at the sampled support height against model walls."""
        if n not in self.walls:
            return "unknown"
        wall = self.walls[n][1]
        y, x = y - self.offset - wall.y, x - self.offset - wall.x
        mask = wall.expanded
        h, w = mask.shape
        if not (0 <= y < h and 0 <= x < w):
            return "accessible"
        if mask[y, x]:
            return "restricted"
        if not all(
            a.any() for a in (mask[y, :x], mask[y, x:], mask[:y, x], mask[y:, x])
        ):
            return "accessible"
        _, _, _, (left, top, width, height) = cv2.floodFill(
            mask.copy(), None, (int(x), int(y)), 2
        )
        return (
            "restricted"
            if left == 0 or top == 0 or left + width == w or top + height == h
            else "potentially_trapped"
        )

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
        while self.walls:
            n = next(iter(self.walls))
            if layer.z - layer.height - self.walls[n][0] <= 3.0001:
                break
            del self.walls[n]
        if model:
            pos = self.indices(model)
            first = self.first[pos]
            gap = layer.z - layer.height - self.floor[pos]
            hit = (first > 0) & (gap > 0) & (gap <= 3.0001)
            if hit.any():
                # A free edge can hide a trapped one on the same roof.
                indices = np.flatnonzero(hit)
                closest = indices[gap[hit].argmin()]
                probes = {closest}
                for axis in pos:
                    points = axis[hit]
                    probes.update((indices[points.argmin()], indices[points.argmax()]))
                order = ("accessible", "unknown", "restricted", "potentially_trapped")
                samples = {}
                for j in sorted(probes):
                    row, col = (axis[j] for axis in pos)
                    n = int(self.last[row, col])
                    samples[j] = (self.access(n, row, col), n)
                k = max(samples, key=lambda j: order.index(samples[j][0]))
                access, sample_layer = samples[k]
                self.events.append(
                    {
                        "roof_layer": layer.number,
                        "roof_mm": round(layer.z, 4),
                        "sample_layer": sample_layer,
                        "access": access,
                        "probes": len(samples),
                        "support_layers": [
                            int(first[indices].min()),
                            int(self.last[tuple(axis[indices] for axis in pos)].max()),
                        ],
                        "min_slot_mm": round(float(gap[closest]), 3),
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
            if model:
                step = self.step
                dx, dy = -model.x % step, -model.y % step
                walls = model.pixels[dy::step, dx::step].copy()
                if walls.size:
                    self.walls[layer.number] = (
                        layer.z,
                        Patch((model.x + dx) // step, (model.y + dy) // step, walls),
                    )
            pos = self.indices(support)
            floor = self.floor[pos]
            mark = (floor > 0) & (floor < layer.z - 0.001)
            pos = tuple(axis[mark] for axis in pos)
            first = self.first[pos]
            self.first[pos] = np.where(first, first, layer.number)
            self.last[pos] = layer.number


def free_samples(x, y, patches):
    """Return unbacked samples and their half-open runs on either sampling grid."""
    free = np.ones(x.size, bool)
    for p in patches:
        h, w = p.pixels.shape
        inside = (x >= p.x) & (x < p.x + w) & (y >= p.y) & (y < p.y + h)
        free[inside] &= p.pixels[y[inside] - p.y, x[inside] - p.x] == 0
    return free, np.flatnonzero(np.diff(free, prepend=False, append=False))


def bridge_span(paths, patches, scale):
    """Longest continuous unbacked part of an extrusion centerline."""
    longest = run = 0.0
    end = None
    last = None
    for path in paths:
        for a, b in itertools.pairwise(path):
            if last != a:
                run = 0
            last = b
            length = math.dist(a, b)
            count = max(1, math.ceil(length * scale))
            t = (np.arange(count) + 0.5) / count
            x, y = (
                np.rint((u + t * (v - u)) * scale).astype(int) for u, v in zip(a, b)
            )
            free, edges = free_samples(x, y, patches)
            if not edges.size:
                run = 0
                continue
            spans = (edges[1::2] - edges[::2]) * length / count
            if free[0]:
                spans[0] += run
            best = spans.argmax()
            if spans[best] > longest:
                longest = float(spans[best])
                j = edges[2 * best + 1] - 1
                end = [int(x[j]) / scale, int(y[j]) / scale]
            run = spans[-1] if free[-1] else 0
    return round(longest, 3), end


def findings(report):
    """Rank prompts without discarding any original flags."""
    for s in report["starts"]:
        if s["flags"]:
            high = len(s["flags"]) > 1 or not s["backing"]
            yield {
                "priority": "high" if high else "medium",
                "kind": "start",
                "layer": s["start"],
                "xy_mm": s["xy_mm"],
                "z_mm": s["z_mm"],
                "flags": s["flags"],
                **({"seed_xy_mm": s["seed_xy_mm"]} if "seed_xy_mm" in s else {}),
                "area_mm2": s["first_mm2"],
                "isolated_layers": s["isolated_layers"],
                "backing_pct": (s["backing"] or {}).get("overlap_pct", 0),
                "gap_mm": (s["backing"] or {}).get("gap_mm"),
            }
    for s in report["slender_supports"]:
        yield {
            "priority": "high",
            "kind": "tower",
            "layer": s["start"],
            "xy_mm": s["xy_mm"],
            "z_mm": s["bottom_mm"],
            "rise_mm": s["rise_mm"],
            "min_width_mm": s["min_width_mm"],
            "min_area_mm2": s["min_area_mm2"],
            "max_between_junctions_mm": s["max_between_junctions_mm"],
        }
    for s in report["removal_checks"]:
        rank = {"accessible": "low", "potentially_trapped": "high"}.get(
            s["access"], "medium"
        )
        yield {
            "priority": rank,
            "kind": "slot",
            "layer": s["roof_layer"],
            "xy_mm": s["sample_xy_mm"],
            "z_mm": s["roof_mm"],
            "sample_layer": s["sample_layer"],
            "access": s["access"],
            "area_mm2": s["projected_mm2"],
        }


def compare(old, new):
    """Pair closest candidates first, breaking ties by stable review order."""
    previous = old["review"]
    current = new["review"]
    pairs = []
    for i, a in enumerate(previous):
        for j, b in enumerate(current):
            dz = abs(a["z_mm"] - b["z_mm"])
            if a["kind"] == b["kind"] and dz <= 0.25:
                distance = math.dist(a["xy_mm"], b["xy_mm"])
                if distance <= 1:
                    pairs.append((distance + dz, a != b, i, j))
    remaining = dict(enumerate(previous))
    matched = {}
    for _, _, i, j in sorted(pairs):
        if i in remaining and j not in matched:
            matched[j] = remaining.pop(i)
    changes = []
    for j, item in enumerate(current):
        if j not in matched:
            changes.append({"new": item})
        elif matched[j] != item:
            changes.append({"before": matched[j], "after": item})
    before, after = old.get("profile", {}), new.get("profile", {})
    return {
        "previous_sha256": old["sha256"],
        "profile_changes": {
            key: {"before": before.get(key), "after": after.get(key)}
            for key in sorted(before.keys() | after.keys())
            if before.get(key) != after.get(key)
        },
        "delta": {
            k: round(new[k] - old[k], 4)
            for k in (
                "grams",
                "seconds",
                "base_model_mm2",
                "base_support_mm2",
                "base_support_components",
                "elevated_starts",
                "longest_bridge_mm",
                "layer_span_mm",
                "max_narrow_rise_mm",
                "min_backing_pct",
            )
            if k in old and k in new
        },
        "changes": changes,
        "no_longer_detected": list(remaining.values()),
    }


def interface_gaps(info):
    """Compare starts with nonzero reported interface coverage to a header gap."""
    raw = info["profile"].get("support_top_z_distance", "")
    nominal = (
        float(raw) if re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw) else None
    )
    if nominal is not None and not math.isfinite(nominal):
        nominal = None
    for index, start in enumerate(info["starts"]):
        backing = start["backing"]
        if start["bed"] or not backing or not backing["interface_pct"]:
            continue
        gap = backing["gap_mm"]
        yield {
            "layer": start["start"],
            "xy_mm": start["xy_mm"],
            "start_index": index,
            "interface_layer": backing["layer"],
            "interface_pct": backing["interface_pct"],
            "gap_mm": gap,
            "delta_from_profile_mm": round(gap - nominal, 4)
            if nominal is not None
            else None,
        }


class Body:
    """Combine deposited volume once, even when branches split and rejoin."""

    def __init__(self, sid, patch, bed, scale):
        self.representative = sid
        self.ids = [sid]
        self.moment = np.zeros(4)
        self.hull = None
        self.result = {"contact_mm2": 0}
        if bed:
            contours, _ = cv2.findContours(
                patch.pixels.view(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            self.hull = cv2.convexHull(np.concatenate(contours)).astype(np.float32)
            self.hull += (patch.x, patch.y)
            self.hull /= scale
            self.result["contact_mm2"] = round(
                np.count_nonzero(patch.pixels) / scale**2, 4
            )

    def merge(self, other, bodies):
        self.moment += other.moment
        self.representative = min(self.representative, other.representative)
        self.ids.extend(other.ids)
        for j in other.ids:
            bodies[j] = self
        if other.hull is not None:
            self.hull = (
                other.hull
                if self.hull is None
                else cv2.convexHull(np.concatenate((self.hull, other.hull)))
            )
            self.result["contact_mm2"] = round(
                self.result["contact_mm2"] + other.result["contact_mm2"], 4
            )
            if other.result.get("min_margin_mm", math.inf) < self.result.get(
                "min_margin_mm", math.inf
            ):
                self.result.update(
                    {k: other.result[k] for k in ("min_margin_mm", "min_layer")}
                )

    def measure(self, n):
        x, y, z = self.moment[:3] / self.moment[3]
        self.result.update(last=n, centroid_mm=[round(float(v), 3) for v in (x, y, z)])
        if self.hull is not None:
            margin = round(
                cv2.pointPolygonTest(self.hull, (float(x), float(y)), True), 3
            )
            self.result["margin_mm"] = margin
            self.result["footing_exposure"] = round(
                max(0.0, -margin) / math.sqrt(self.result["contact_mm2"]), 4
            )
            self.result["margin_over_height"] = round(float(margin / z), 4)
            if margin < self.result.get("min_margin_mm", math.inf):
                self.result.update(min_margin_mm=margin, min_layer=n)


def crossings(layer, targets, z, scale, results, snapshot):
    """Sample straight travel over the preceding surface, trimming 0.5 mm at both ends."""
    if not targets:
        return
    moves = np.asarray(layer.travel)
    delta = moves[:, 2:4] - moves[:, :2]
    length = np.hypot(*delta.T)
    counts = np.where(length > 1, np.ceil((length - 1) * 10) + 1, 0).astype(int)
    index = np.repeat(np.arange(len(moves)), counts)
    if not index.size:
        return
    step = np.arange(index.size) - np.repeat(counts.cumsum() - counts, counts)
    t = (0.5 + step * (length[index] - 1) / (counts[index] - 1)) / length[index]
    xy = moves[index, :2] + delta[index] * t[:, None]
    px, py = np.rint(xy * scale).astype(int).T
    for patch, kinds in targets:
        x, y = px - patch.x, py - patch.y
        h, w = patch.pixels.shape
        valid = np.flatnonzero((x >= 0) & (x < w) & (y >= 0) & (y < h))
        labels = patch.pixels[y[valid], x[valid]]
        for kind in sorted(set(kinds.values())):
            hits = valid[np.isin(labels, [i for i, k in kinds.items() if k == kind])]
            if not hits.size:
                continue
            gap = (
                moves[index[hits], 4]
                + t[hits] * (moves[index[hits], 5] - moves[index[hits], 4])
                - z
            )
            lowest = gap.argmin()
            observation = {
                "min_gap_mm": round(float(gap[lowest]), 4),
                "layer": layer.number,
                "xy_mm": xy[hits[lowest]].round(3).tolist(),
            }
            count = len(np.unique(index[hits]))
            low = len(np.unique(index[hits[gap <= 0.0001]]))
            if snapshot is not None:
                snapshot[kind] = dict(observation, moves=count, at_or_below=low)
            row = results.setdefault(kind, {"moves": 0, "at_or_below": 0})
            row["moves"] += count
            row["at_or_below"] += low
            if observation["min_gap_mm"] < row.get("min_gap_mm", math.inf):
                row.update(observation)


def balance(bodies):
    return [
        dict(b.result, start_index=i)
        for i, b in bodies.items()
        if i == b.representative
    ]


def stroke_profile(paths, below, scale, width):
    """Sample a continuous stroke in deposition order at raster pitch."""
    points = np.asarray(
        [paths[0][0][0]] + [p for path, _, _ in paths for p in path[1:]]
    )
    delta = np.diff(points, axis=0)
    dist = np.hypot(*delta.T).cumsum()
    total = dist[-1]
    count = max(1, math.ceil(total * scale))
    step = total / count
    d = (np.arange(count) + 0.5) * step
    knots = np.r_[0, dist]
    x, y = (np.rint(np.interp(d, knots, c) * scale).astype(int) for c in points.T)
    free, edges = free_samples(x, y, below)
    left = edges[0] if edges.size else count
    right = count - edges[-1] if edges.size else count
    lead = edges[1] if free[0] else 0
    spans = edges[1::2] - edges[::2]
    longest = spans.max(initial=0)
    turns = np.abs(np.diff(np.unwrap(np.arctan2(delta[:, 1], delta[:, 0]))))
    turn = float(turns.max(initial=0))
    local = ()
    if width and longest * step >= width and turn >= math.radians(30):
        # Only consider samples on the same free run and within 2 mm along it.
        near = np.zeros(count, bool)
        corners = dist[:-1][turns >= math.radians(30)]
        for a, b in edges.reshape(-1, 2):
            if (b - a) * step < width:
                continue
            for corner in corners[(corners >= a * step) & (corners <= b * step)]:
                lo, hi = np.searchsorted(d, [corner - 2, corner + 2])
                near[max(a, lo) : min(b, hi)] = True
        local = np.column_stack((x[near], y[near])) / scale
    return {
        "xy_mm": points[0].tolist(),
        "lead_mm": round(float(lead * step), 3),
        "start_anchor_mm": round(float(left * step), 3),
        "end_anchor_mm": round(float(right * step), 3),
        "free_mm": round(float(longest * step), 3),
        "backed_pct": round(float((~free).mean() * 100), 1),
        "turn_deg": round(math.degrees(turn), 1),
        "probe_mm": [int(x[left]) / scale, int(y[left]) / scale]
        if edges.size
        else points[0].tolist(),
    }, local


def later_crossing(travel, end, point, z, width, clock):
    """Lowest commanded clearance across one or more sampled points."""
    if not travel.size:
        return {}
    moves = travel[travel[:, 6] >= end]
    if not moves.size:
        return {}
    a = moves[:, :2]
    delta = moves[:, 2:4] - a
    length = np.hypot(*delta.T)
    point = np.atleast_2d(point)[:, None, :]
    t = ((point - a) * delta).sum(axis=-1) / length**2
    dx, dy = np.moveaxis(a + delta * t[..., None] - point, -1, 0)
    hit = (
        (t * length >= 0.5)
        & ((1 - t) * length >= 0.5)
        & (np.hypot(dx, dy) <= width / 2)
    )
    if not hit.any():
        return {}
    gap = moves[:, 4] + t * (moves[:, 5] - moves[:, 4]) - z
    best = np.where(hit, gap, np.inf).argmin()
    sample, i = divmod(int(best), len(moves))
    t, gap, hit = t[sample], gap[sample], hit[sample]
    return {
        "probe_mm": point[sample, 0].tolist(),
        "passes": int(hit.sum()),
        "gap_mm": round(float(gap[i]), 4),
        "pass_delay_s": round(
            float(moves[i, 7] + t[i] * (moves[i, 8] - moves[i, 7]) - clock), 3
        )
        if clock is not None
        else None,
    }


def interface_angle(path, supports, scale):
    """Estimate the local interface direction within 1 mm of the stroke origin."""
    x, y = path[0]
    dx, dy = path[1][0] - x, path[1][1] - y
    for p in reversed(supports):
        if p.pixels.dtype != np.uint8:  # model component IDs can also equal 2
            continue
        u, v = round(x * scale) - p.x, round(y * scale) - p.y
        if not (0 <= v < p.pixels.shape[0] and 0 <= u < p.pixels.shape[1]):
            continue
        mask = (
            p.pixels[
                max(0, v - scale) : v + scale + 1, max(0, u - scale) : u + scale + 1
            ]
            == 2
        )
        m = cv2.moments(mask.view(np.uint8), binaryImage=True)
        a, b = m["mu20"] - m["mu02"], 2 * m["mu11"]
        if math.hypot(a, b) > 0.5 * (m["mu20"] + m["mu02"]):
            angle = math.atan2(dy, dx) - math.atan2(b, a) / 2
            return round(math.degrees(math.acos(abs(math.cos(angle)))), 1)
    return None


def inspect_strokes(layer, model, below, scale, starts, isolated, visits, out):
    travel = np.asarray(layer.travel)
    for j, (i, role, clock, speed, temp, fan) in enumerate(layer.strokes):
        end = (
            layer.strokes[j + 1][0] if j + 1 < len(layer.strokes) else len(layer.model)
        )
        path, width, _ = layer.model[i]
        x, y = path[0]
        label = model.pixels[round(y * scale) - model.y, round(x * scale) - model.x]
        sid = starts.pop(label, None)
        cell = round(x), round(y)
        old = visits.get(cell)
        visits[cell] = clock
        if (
            sid is None
            and label not in isolated
            and role not in ("Bridge", "Internal bridge", "Overhang wall")
        ):
            continue
        row, local = stroke_profile(
            layer.model[i:end],
            below,
            scale,
            width if role == "Overhang wall" and travel.size else None,
        )
        # Bound temporary arrays even on a long, tightly curved stroke.
        for pos in range(0, len(local), 64):
            crossing = later_crossing(
                travel, end, local[pos : pos + 64], layer.z, width, clock
            )
            if crossing.get("gap_mm", math.inf) < out["local_curl"].get(
                "gap_mm", math.inf
            ):
                out["local_curl"] = dict(crossing, layer=layer.number)
        row.update(
            layer=layer.number,
            role=role,
            fan_command=fan,
            nozzle_c=temp,
            speed_mm_s=round(speed, 2) if speed else None,
            flow_mm3_s=round(speed * width * layer.height, 3) if speed else None,
            revisit_s=round(clock - old, 3)
            if clock is not None and old is not None
            else None,
        )
        if row["free_mm"]:
            row.update(
                later_crossing(travel, end, row["probe_mm"], layer.z, width, clock)
            )
        if sid is not None:
            out["first_strokes"].append(
                dict(
                    row,
                    start_index=sid,
                    interface_angle_deg=interface_angle(path, below, scale),
                )
            )
        if role in ("Bridge", "Internal bridge") and row["free_mm"] > out["bridge"].get(
            "free_mm", 0
        ):
            out["bridge"] = row
        if row["revisit_s"] is not None and row["revisit_s"] < out["thermal"].get(
            "revisit_s", math.inf
        ):
            out["thermal"] = row
        if role == "Overhang wall" and row["free_mm"] >= width:
            score = (
                row.get("gap_mm", math.inf) <= 0.05,
                row["turn_deg"] >= 30,
                row["free_mm"],
            )
            if score > tuple(out["curl"].get("rank", ())):
                out["curl"] = dict(row, rank=list(score))


def narrow_foundation(tower):
    broad_wall = (
        tower["foundation"] == "elevated"
        and tower["base_width_mm"] >= 4
        and tower["base_mm2"] >= 4 * tower["base_width_mm"] ** 2
    )
    return tower["max_rise_over_base_width"] >= 3 and not broad_wall


def isolated_tip(info):
    return any(
        s.get("isolated_layers", 0) >= info["long_layers"]
        and s["first_mm2"] <= info["small_mm2"]
        for s in info["starts"]
    )


def curl_crossing(e, legacy):
    if legacy:
        return e["curl"]["turn_deg"] >= 30 and e["curl"].get("gap_mm", math.inf) <= 0.05
    return e["local_curl"].get("gap_mm", math.inf) <= 0.05


def predict(info, legacy=False):
    """Outcome-independent screens. Only high counts as predicted interruption."""
    e = info["engineering"]
    high = []
    watch = []
    if info["slender_supports"]:
        high.append("slender_support")
    towers = e["towers"]
    if any(
        t["rise_over_base_width"] >= 3 if legacy else narrow_foundation(t)
        for t in towers
    ):
        high.append("narrow_foundation")
    elif towers:
        watch.append("flexible_section")
    outside = [
        b
        for b in info["balance"]
        if b.get("margin_mm", 0) < 0 and b["centroid_mm"][2] >= RISE_MM
    ]
    if outside:
        severe = legacy or any(b["footing_exposure"] >= 1.5 for b in outside)
        (high if severe else watch).append("outside_footing")
    if isolated_tip(info):
        high.append("isolated_tip")
    elif any(s["lead_mm"] > 0 for s in e["first_strokes"]):
        watch.append("unbacked_start")
    bridge = e["bridge"]
    if bridge and not (bridge["start_anchor_mm"] and bridge["end_anchor_mm"]):
        watch.append("bridge_end")
    if e["curl"]:
        if curl_crossing(e, legacy):
            high.append("curl_crossing")
        else:
            watch.append("overhang")
    if e["thermal"].get("revisit_s", math.inf) < 2:
        watch.append("short_revisit")
    return {
        "risk": "high" if high else "review" if watch else "low",
        "high": high,
        "watch": watch,
        "removal_review": bool(info["removal_checks"]),
    }


def history_matches(report, path):
    """Only compare the selected dimensions of a recorded case at the same resolution."""
    metrics = {
        "base_model_mm2": report["base_model_mm2"],
        "layers": report["layers"],
        "max_narrow_rise_mm": report["max_narrow_rise_mm"],
        "isolation": max(
            (s.get("isolated_layers", 0) for s in report["starts"]), default=0
        ),
        "removal_count": len(report["removal_checks"]),
        "tower_flex": max(
            (t["flex_index"] for t in report["engineering"]["towers"]), default=0
        ),
        "free_lead_mm": max(
            (t["lead_mm"] for t in report["engineering"]["first_strokes"]), default=0
        ),
        "outside_mm": max([0] + [-b.get("margin_mm", 0) for b in report["balance"]]),
    }
    cases = json.loads(path.read_text())
    if not isinstance(cases, list):
        raise ValueError("Expected a history list")  # noqa: TRY004
    seen = set()
    for case in cases:
        try:
            values = case["metrics"]
            if not values or not all(
                k in metrics and math.isfinite(v) and v >= 0 for k, v in values.items()
            ):
                raise ValueError("Invalid history measurements")
            digest = case["sha256"]
            if not re.fullmatch("[a-f0-9]{64}", digest) or digest in seen:
                raise ValueError("Invalid or duplicate history digest")
            seen.add(digest)
            exact = digest == report["sha256"]
            same = (
                case["material"] == report["profile"].get("filament_type")
                and case["scale"] == report["pixels_per_mm"]
            )
            item = {
                "source": case["source"],
                "outcome": case["outcome"],
                "exact_replay": exact,
            }
            if "observation" in case:
                obs = case["observation"]
                if obs.get("completion") not in ("finished", "interrupted", "unknown"):
                    raise ValueError("Invalid historical completion")
                item["observation"] = obs
            if exact or (
                same
                and all(
                    math.isclose(metrics[k], v, rel_tol=0.1) for k, v in values.items()
                )
            ):
                yield dict(
                    item, recorded=values, current={k: metrics[k] for k in values}
                )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid history case") from exc


def analyze(stream, scale=20, small=1.0, long=10, span_layer=None):
    info = {
        "profile": {},
        "brim_moves": 0,
        "pixels_per_mm": scale,
        "small_mm2": small,
        "long_layers": long,
        "support_lookback_mm": LOOKBACK_MM,
        "starts": [],
        "longest_bridge_mm": 0,
        "base_model_mm2": 0.0,
    }
    bodies = {}
    info["travel_crossings"] = {}
    engineering = info["engineering"] = {
        "first_strokes": [],
        "bridge": {},
        "curl": {},
        "local_curl": {},
        "thermal": {},
    }
    visits = {}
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
        snapshot = info.setdefault("layer_crossings", {}) if span_layer == n else None
        if layer.travel:
            targets = []
            if prev and prev_z == prior_z:
                kinds = {
                    i: "isolated"
                    if all(not starts[j]["bed"] and not starts[j]["join"] for j in ids)
                    else "model"
                    for i, ids in prev_roots.items()
                }
                targets.append((prev, kinds))
            if stability.z == prior_z:
                slender = {
                    i: "slender_support"
                    for i, branch in stability.runs.items()
                    if prior_z - branch.run["bottom_mm"] >= RISE_MM - 1e-5
                }
                if slender:
                    targets.append((stability.previous, slender))
            crossings(
                layer, targets, prior_z, scale, info["travel_crossings"], snapshot
            )
        prior_z = layer.z
        bottom = layer.z - layer.height
        while history and bottom - history[0][1] > LOOKBACK_MM + 0.0001:
            history.popleft()
        support = raster(layer.supports, scale) if layer.supports else None
        if support:
            support_last = n
            component_count = stability.update(layer, support, prev, prev_z)
        if n == 1:
            info["base_support_mm2"] = (
                round(np.count_nonzero(support.pixels) / scale**2, 2) if support else 0
            )
            info["base_support_components"] = component_count if support else 0
        current = None
        if layer.model:
            current = raster(layer.model, scale)
            below = [p for _, z, p in history if -0.001 <= bottom - z <= 0.4]
            if prev and abs(bottom - prev_z) < 0.002:
                below.append(prev)
            if layer.bridges or span_layer == n:
                if span_layer == n:
                    span, end = bridge_span((m[0] for m in layer.model), below, scale)
                    info.update(
                        span_layer=n, layer_span_mm=span, layer_span_end_xy_mm=end
                    )
                span, end = bridge_span(layer.bridges, below, scale)
                if span > info["longest_bridge_mm"]:
                    info.update(
                        longest_bridge_mm=span, bridge_layer=n, bridge_end_xy_mm=end
                    )
            num, labels, stats, centers = cv2.connectedComponentsWithStats(
                current.pixels
            )
            if n == 1:
                info["base_model_mm2"] = round(
                    int(stats[1:, cv2.CC_STAT_AREA].sum()) / scale**2, 2
                )
            new_starts = {}
            roots = {}
            for i in range(1, num):
                patch, area = current.component(labels, stats, i)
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
                    # A hollow component can share its centroid with another island.
                    if not starts[sid]["bed"] and labels[round(cy), round(cx)] != i:
                        starts[sid]["seed_xy_mm"] = patch.interior(scale)
                    if not starts[sid]["bed"]:
                        new_starts[i] = sid
                    roots[i] = {sid}
                    bodies[sid] = Body(sid, patch, starts[sid]["bed"], scale)
                    ids = roots[i]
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
                body = bodies[min(ids)]
                for j in sorted(ids):
                    if bodies[j] is not body:
                        body.merge(bodies[j], bodies)
                x, y = (centers[i] + (current.x, current.y)) / scale
                body.moment += np.array([x, y, layer.z - layer.height / 2, 1]) * (
                    area * layer.height
                )
            for body in {bodies[min(group)] for group in roots.values()}:
                body.measure(n)
            if span_layer == n:
                info["layer_balance"] = balance(bodies)
            prev = Patch(current.x, current.y, labels)
            isolated = {
                i
                for i, ids in roots.items()
                if all(not starts[j]["bed"] and not starts[j]["join"] for j in ids)
            }
            inspect_strokes(
                layer, prev, below, scale, new_starts, isolated, visits, engineering
            )
            prev_roots = roots
            prev_z = layer.z
        removal.update(layer, current, support)
        if support:
            history.append((n, layer.z, support))
    if span_layer is not None and "layer_span_mm" not in info:
        raise ValueError("Requested span layer has no model paths")
    if not starts:
        raise ValueError("No model extrusions detected")
    info["balance"] = balance(bodies)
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
        if not flags:
            s.pop("seed_xy_mm", None)
        s["flags"] = flags
    info["elevated_starts"] = sum(not s["bed"] for s in starts)
    info["slender_supports"] = sorted(
        stability.events.values(), key=lambda event: event["start"]
    )
    info["max_narrow_rise_mm"] = max(
        (r["rise_mm"] for r in info["slender_supports"]), default=0
    )
    if info["elevated_starts"]:
        info["min_backing_pct"] = min(
            (s["backing"] or {}).get("overlap_pct", 0) for s in starts if not s["bed"]
        )
    info["interface_gaps"] = list(interface_gaps(info))
    engineering["towers"] = sorted(
        (
            dict(
                f.peak,
                shared_origin=f.shared,
                max_rise_over_base_width=round(f.max_ratio, 3),
                max_rise_layer=f.max_layer,
            )
            for f in stability.foundations
            if f.peak
        ),
        key=lambda r: -r["flex_index"],
    )
    info["prediction_v24"] = predict(info, legacy=True)
    info["prediction"] = predict(info)
    rank_findings(info)
    info["access_counts"] = dict(Counter(e["access"] for e in removal.events))
    return info


def rank_findings(info):
    info["review"] = sorted(
        findings(info),
        key=lambda item: (
            ("high", "medium", "low").index(item["priority"]),
            item["kind"] == "slot",
            -item.get("isolated_layers", 0),
            -item.get("area_mm2", 0) if item["kind"] == "slot" else 0,
            item["layer"],
        ),
    )
    info["flagged_layers"] = sorted({item["layer"] for item in info["review"]})


def checksum(report):
    return hashlib.sha256(json.dumps(report, allow_nan=False).encode()).hexdigest()


def scan(path, plate, args):
    """Only cache complete numerical results, never file names or comparison state."""
    settings = (args.scale, args.small, args.long, args.span_layer)
    with open_plate(path, plate) as (stream, name):
        if args.cache:
            sha = finish_hash(stream, hashlib.sha256())
            key = hashlib.sha256(
                Path(__file__).read_bytes()
                + repr((sha, settings, cv2.__version__, np.__version__)).encode()
            )
            args.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
            entry = args.cache / (key.hexdigest() + ".json")
            if entry.is_file():
                try:
                    cached = json.loads(entry.read_bytes())
                    stored = cached.pop("checksum")
                    if cached["sha256"] == sha and stored == checksum(cached):
                        rank_findings(cached)
                        return dict(cached, member=name, cache_hit=True)
                except (ValueError, KeyError, TypeError, AttributeError):
                    pass
            stream.seek(0)
        report = analyze(stream, *settings)
        if args.cache:
            if report["sha256"] != sha:
                raise ValueError("Input changed during scan")
            with tempfile.NamedTemporaryFile(dir=args.cache, delete=False) as f:
                # Store the measurements once. Rebuild review and exit flags on every hit.
                data = {
                    k: v
                    for k, v in report.items()
                    if k not in ("flagged_layers", "review")
                }
                f.write(json.dumps({**data, "checksum": checksum(data)}).encode())
            Path(f.name).replace(entry)
        return dict(report, member=name, cache_hit=False)


def refine_start(item, window):
    """Measure the original island inside a centroid-centered 40 px/mm window."""
    sx, sy = item.get("seed_xy_mm", item["xy_mm"])
    x, y = round(40 * sx) - window.x, round(40 * sy) - window.y
    mask = window.pixels
    rows, cols = mask.shape
    if 0 <= x < cols and 0 <= y < rows and mask[y, x]:
        area, _, _, (u, v, w, h) = cv2.floodFill(mask.copy(), None, (x, y), 2, flags=8)
        if u and v and u + w < cols and v + h < rows:
            item["local_area_mm2"] = round(area / 40**2, 4)


def preview(stream, report, destination):
    """Re-render only the top six local windows at 40 pixels/mm."""
    items = report["preview"] = []
    tiles = []
    for item in report["review"]:
        if len(items) == 6:
            break
        if any(
            a["kind"] == item["kind"]
            and math.dist(a["xy_mm"], item["xy_mm"]) < 3
            and abs(a["z_mm"] - item["z_mm"]) < 3
            for a in items
        ):
            continue
        items.append({**item, "view_layer": item.get("sample_layer", item["layer"])})
        tiles.append(np.full((480, 480, 3), (40, 30, 22), np.uint8))
    if items:
        meta = {"profile": {}, "brim_moves": 0}
        for layer in layers(stream, meta, max(i["view_layer"] for i in items)):
            for item, tile in zip(items, tiles):
                if layer.number != item["view_layer"]:
                    continue
                x, y = item["xy_mm"]
                for paths, palette in (
                    (layer.model, [(226, 210, 188)]),
                    (layer.supports, [(174, 189, 35), (60, 188, 250)]),
                ):
                    if paths:
                        window = raster(paths, 40, (x, y))
                        if paths is layer.model and item["kind"] == "start":
                            refine_start(item, window)
                        mask = window.pixels[::-1]
                        for i, color in enumerate(palette, 1):
                            tile[mask == i] = color
                cv2.circle(tile, (240, 239), 28, (100, 101, 255), 3, cv2.LINE_AA)
                tile[:65] = tile[-34:] = (40, 30, 22)
                for row, label in [
                    (
                        27,
                        f"{item['priority'].upper()}   {item['kind']}   /   layer {layer.number}",
                    ),
                    (52, f"X {x:.2f}   Y {y:.2f} mm"),
                    (468, "12 mm wide   +Y up    " + item.get("access", "")),
                ]:
                    cv2.putText(
                        tile,
                        label,
                        (14, row),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.62,
                        (245, 245, 245),
                        1,
                        cv2.LINE_AA,
                    )
        if report["sha256"] != meta["sha256"]:
            raise ValueError("Input changed during preview")
    else:
        tiles = [np.zeros((100, 480, 3), np.uint8)]
        cv2.putText(
            tiles[0],
            "No flagged locations",
            (15, 56),
            0,
            0.8,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
    cols = min(len(tiles), 3)
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    image = np.vstack(
        [np.hstack(tiles[i : i + cols]) for i in range(0, len(tiles), cols)]
    )
    with destination.open("xb") as f:
        f.write(cv2.imencode(".png", image)[1].tobytes())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument(
        "--history",
        type=Path,
        help="private local JSON cases to compare after scanning",
    )
    p.add_argument("--plate", type=int)
    p.add_argument(
        "--span-layer",
        type=int,
        help="check all model centerlines on this layer, including untagged overhangs",
    )
    p.add_argument(
        "--compare", type=Path, help="earlier sliced plate in the same coordinates"
    )
    p.add_argument(
        "--compare-plate",
        type=int,
        help="earlier plate number (defaults to --plate for archives)",
    )
    p.add_argument(
        "--cache", type=Path, help="private local directory for reusable scan results"
    )
    p.add_argument(
        "--preview",
        type=Path,
        help="new PNG for up to six priority locations at 40 pixels/mm",
    )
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
    if args.compare_plate is not None and not args.compare:
        p.error("--compare-plate requires --compare")
    if not 0 < args.small < math.inf or args.long < 1:
        p.error("thresholds must be positive and finite")
    cv2.setNumThreads(2)
    try:
        report = scan(args.file, args.plate, args)
        if args.history:
            matches = list(history_matches(report, args.history))
            report["history_matches"] = matches
            # Only observations from distinct other jobs can inform calibration.
            report["similar_outcomes"] = dict(
                Counter(
                    m["observation"].get("completion", "unknown")
                    for m in matches
                    if not m["exact_replay"] and "observation" in m
                )
            )
        if args.compare:
            plate = args.compare_plate
            if plate is None and args.compare.suffix.lower() != ".gcode":
                plate = args.plate
            report["comparison"] = compare(scan(args.compare, plate, args), report)
        if args.preview:
            with open_plate(args.file, args.plate) as (stream, _):
                preview(stream, report, args.preview)
    except (
        ValueError,
        IndexError,
        OverflowError,
        OSError,
        zipfile.BadZipFile,
        cv2.error,
    ) as e:
        print(f"Analysis incomplete: {e}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, allow_nan=False))
    if args.fail_on_review and report["flagged_layers"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
