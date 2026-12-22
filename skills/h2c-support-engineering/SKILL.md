---
name: h2c-support-engineering
description: Review Bambu Studio H2C supports before printing or after a failure. Scan sliced plates for isolated starts, tall narrow supports, interface gaps and support between lips. Use for PLA or PETG, tipping, nozzle travel, support stability, release, annotated previews, comparing Studio settings and diagnosing support failures.
---

# H2C support engineering

Use this read-only check alongside geometry preflight and Studio Preview. Keep
the printed archive intact. A request for analysis grants no printer control.

## Run the whole plate

Find the actual dispatched slice or a full slice with the same plate G-code
SHA-256. For an STL or editable project alone, do a geometry review and identify
what still needs slicing. Use Bambu Studio when slicing is in scope.

From the skill directory, pass an absolute input path. The helper reads the ZIP
member directly or accepts a standalone .gcode. For multiple plates specify
`--plate N` and check each relevant plate separately.

```sh
uv run scripts/analyze.py "/path/to/job.gcode.3mf" --plate 1 --fail-on-review
```

Read the JSON on stdout. With `--fail-on-review`, exit 2 means the scan
completed with flagged layers. Review each finding and record the decision
or revise and reslice. Without the flag a completed scan always returns 0.
Exit 1 means incomplete analysis. Inspect the dialect or plate selection. Compare
`member`, `sha256`, layer count, printer, nozzle and filament with the job.
Do not infer a physical spool or nozzle assignment from the profile alone.

## Review the v2.4.1 prediction

Compare `prediction` with `prediction_v24` from the same scan. A downgrade
still warrants inspection. Keep both predictions with the plate digest for
prospective testing.

Read `prediction.high` and `prediction.watch` even on exit 0. Match each
reason to a layer and XY using `engineering`, `starts` and `balance`.
Use the [engineering guide](references/design.md#interpret-the-v24-prediction)
for the tower, stroke, curl, thermal and foundation checks. These screens
are advisory. State the leading vulnerability and one controlled reslice.
Report removal and completion separately. Withhold history for evaluation.

## Check stability even with zero flags

Use these measurements as prompts for inspection. They leave the exit
code unchanged. Run `--span-layer N` on the last known upright model layer
to see `layer_balance` and `layer_crossings` there. Compare aligned revisions.

- In `balance`, find each connected body's representative `starts[start_index]`.
  Estimate the centroid from rasterized model area times layer height at
  uniform density. Feet combine when paths join. Splits retain their common
  base. Check contact area and signed distance to the model bed contact
  convex hull. A negative `margin_mm` puts the projected centroid outside.
  Missing margin means no traced model footing. Inspect the minimum layer
  (which can precede a merge) and the final margin divided by centroid
  height. A small positive ratio warrants checking lateral loads. Preview
  actual support, brim and attachment. The estimate excludes those effects,
  adhesion, flex and acceleration. A temporary negative margin alone cannot
  predict a fall.
- For each slender run inspect `min_overlap_pct`, the smallest percentage
  of a continuing section over any support immediately below. Check that
  layer and `max_offset_mm`, the largest centroid shift from the first
  narrow section. A split can shift the centroid. Trace the load to the bed
  or model in Preview and check for lateral ties.
- `travel_crossings` counts straight non-extruding G0/G1 moves with known
  commanded Z across the previous layer's model, unjoined starts or supports
  already qualifying as slender. One move can cross several categories.
  Check `at_or_below` and the lowest interpolated gap at the reported XY.
  Sampling at up to 0.1 mm intervals omits 0.5 mm at either end, moves
  longer than 1 m, arcs, wipes and same-layer deposition. Check those in
  Preview along with curl and nozzle clearance. A positive gap cannot rule
  out a strike. After a G92 Z reset during the build, travel clearance
  requires a known nozzle height immediately before the reset.

Optionally pass `--history cases.json` with a private list of objects containing
`source`, `outcome`, plate G-code `sha256`, `material` (exact filament_type),
`scale` (pixels/mm) and a nonempty `metrics` object. Select numeric keys from
`layers`, `base_model_mm2`, `max_narrow_rise_mm`, `isolation` (longest in
layers), `removal_count`, peak `tower_flex`, longest `free_lead_mm` and maximum final
`outside_mm`. Include dimensions that distinguish the failure.
`history_matches` separates exact replays from same-material, same-scale
comparisons within 10% of the larger value on every selected metric. This
is a search heuristic. Check geometry and settings before drawing conclusions.
An optional `observation` object has `completion` set to `finished`,
`interrupted` or `unknown`. Record material condition, defect interval,
intervention, removal and fit when known. `similar_outcomes` counts matched
observations excluding exact replays. Use unique lowercase digests.
History cannot change the prediction. Keep the output private. The cache
excludes case records.

## Choose the relevant guide

Read the matching sections as needed. The guides work offline. Use the
linked sources to recheck settings when Studio or the material changes.

| Question | Guide | Start with |
|---|---|---|
| Why did a setting fail to change the paths? | [Bambu Studio settings](references/studio.md) | `profile`, `comparison.profile_changes`, `interface_gaps` and the object's overrides |
| What failed first, and should we redesign or move support? | [Design and diagnosis](references/design.md) | `starts`, `slender_supports`, bridge anchors and the first visible defect |
| Will the support release without damaging the part? | [Removal and materials](references/removal.md) | `removal_checks`, the interface material, tool access and actual residue |

For each significant finding, give the measured XY and layers, the likely
mechanism and a competing explanation. Pick one change and say what should
differ in the reslice. Name the control and the physical check that would
decide the outcome. Distinguish measured paths, preset intent, evidence
from another printer and physical observations. Cite the relevant source
when recommending a setting. If evidence conflicts, describe the uncertainty.

## Review a revision

```sh
uv run scripts/analyze.py revised.gcode.3mf --plate 1 --compare prior.gcode.3mf \
  --preview review.png --cache "$HOME/.cache/h2c-support" --fail-on-review
```

All three options are independent. Keep reports, images and caches private.
The first height annotation defines the layer. Check `feature_height_layers`
where a later feature uses a different height.

- Start with `review`. High priority covers slender towers, possibly enclosed
  samples, missing backing and starts with multiple flags. Medium covers other
  flagged starts and uncertain or restricted access. Low means the sampled
  points have straight exits. Every priority still triggers review.
- `--compare` subtracts the earlier plate from the current one. Use
  `--compare-plate N` if the old archive uses another plate number. Time in
  seconds and mass in grams are Studio estimates when available. Pair findings of
  the same kind within 1 mm XY and 0.25 mm Z. The closest pair by XY
  distance plus absolute Z difference is matched first. Ties favor identical
  findings, then review order. Each location can match only once.
  `comparison.profile_changes` compares the selected header fields as
  strings. A null value means the field was absent. A setting can be
  inactive or overridden. Identical headers can produce different paths.
  Check placement and orientation first. A moved part or changed sample can
  appear as a new and a missing finding. Verify both in Studio.
- `--preview` writes a new PNG of up to six distinct priority locations.
  Each panel is 12 mm wide at 40 pixels/mm, with positive Y up. Gray shows
  model, teal support and yellow interface. Red circles mark the sample
  or centroid. Slots show the sampled support layer below the roof.
  `preview[].local_area_mm2` remeasures a complete start inside the window.
  If the centroid misses its own component, the scan supplies an interior
  point in `seed_xy_mm`. Confirm ambiguous shapes at full scale.
- `--cache` reuses a scan by plate G-code SHA-256, settings, analyzer source
  and library versions. The cache stores JSON including profile metadata.
  Use a trusted local directory. Omit the option for an independent scan.
  The analyzer checks cached measurements and rebuilds review flags on every
  hit. Previews parse through the last requested layer and hash the rest.

## Interpret the measurements

- `interface_gaps` lists elevated starts whose nearest overlapping
  support has positive `interface_pct` after rounding to 0.1%. Use
  `starts[start_index]` because two islands can share the same centroid.
  A tiny overlap may represent an edge. Check the local coverage at
  `--scale 40` before treating that gap as typical of the whole patch.
  `delta_from_profile_mm` is the measured gap minus the header top Z
  distance. A negative value means a tighter gap. Missing or non-scalar
  settings give null. This comparison leaves the review flags unchanged.
  Check actual Z increments and local overrides before adjusting a gap.
- Read `slender_supports` even when `elevated_starts` is zero. The scanner follows
  connected support, transition and interface paths with XY overlap on
  consecutive support heights. It flags a continuous rise of at least 20 mm
  where the short side of each rotated bounding rectangle stays at or below
  4 mm. These thresholds prompt manual review and do not predict strength.
  `xy_mm` locates the first narrow section. `bottom_mm` is its underside.
  `last` and `top_mm` follow the highest descendant after a split. At a merge
  the longest run continues. Extrema include every narrow branch from the
  same origin, even one that ends early. For equally high tips the smaller
  final section supplies the last area and junction. A broad layer or loss
  of contact resets the run.
  The box includes voids. Compare rise divided by minimum width,
  deposited area at the start and narrowest section, and the largest
  percentage area drop between layers. Check splits at the reported drop.
  Base overlap uses contiguous support and a separate projection onto the
  most recent model layer within 1 mm. Neither proves bonding.
  `max_between_junctions_mm` measures vertical separation between support
  merges or run ends. A merge may provide no useful bracing.
- `longest_bridge_mm` samples continuous centerlines tagged Bridge or
  Internal bridge at raster pitch. Backing includes contiguous model and
  projected support within 0.4 mm below the underside. Check the reported
  layer and both anchors. Zero can mean no tagged bridge moves. Inspect
  untagged overhangs with `--span-layer N`. This checks all model paths
  on that layer and reports the longest unbacked path and its last sampled
  XY. Compare only aligned layers. A curved extrusion can exceed the
  straight gap. Span measurements alone do not trigger a flag.
- In Preview inspect the first contact, especially above a slope, then
  follow the support to its roof. Check for thin walls, weak ties, nozzle
  travel across the tip and removal access. Check wide or interrupted
  structures manually too. For a short arch, compare a local blocker and
  verify both anchors and the closing layer. For a long span, retain backing
  and compare a broader base, ties or a different orientation. Compare the
  old and new scans at the same scale and record the remaining physical check.

- Check **base stability** separately. `base_model_mm2` measures the union of
  model paths on layer 1, excluding support and brim. This is plate-wide.
  Check each object's feet and height even when there are no flags.
  `base_support_components` and
  `base_support_mm2` count connected support footprints at layer 1 excluding
  brim. `brim_moves` counts tagged extrusion moves. Inspect local ties,
  narrow sections and height in Preview before blaming bed adhesion.
- Review every non-bed entry in `starts`. Locate the patch by its centroid
  `xy_mm` and 1-based layer. `first_mm2` estimates the whole connected
  patch on its first layer. `backing` identifies the nearest earlier support
  layer with XY overlap within 1 mm below the underside. Percentages are
  fractions of the patch over support and over interface on that one layer.
  `gap_mm` uses actual model Z minus layer height minus support Z.
- `join` is the first layer connected to an older model lineage.
  `isolated_layers` excludes the joining layer. A null join can mean a stand-alone
  supported object. Check where its paths end. Prioritize small patches that
  stay separate, even with substantial interface underneath. Defaults
  `--small 1` mm² and `--long 10` layers are adjustable review prompts.
- `removal_checks` samples vertical model/support/model stacks in slots up to
  3 mm high on a roughly 0.2 mm grid. Start with the largest projected areas.
  Inspect from the indicated sample XY through the roof. Find actual tool
  access, grip, break lines and a withdrawal path that clears fragile lips.
  The tightest point and XY extremes give up to five probes per roof.
  Each tests the last support layer there, with model walls expanded by
  one grid cell. The most restrictive probe sets the label. A clear
  cardinal ray is accessible. A blocked starting point or winding exit
  is restricted. An enclosed flood fill is potentially trapped. Missing
  same-layer model data gives unknown. Multiple slots can share one roof.
  Inspect the entire area even for accessible points. Tool size, intact
  removal, bonding and out-of-plane paths remain untested.
- `flagged_layers` combines flagged starts, tower starts and removal roofs. An empty list
  still needs bridge, overhang and release review. The helper groups
  nominal extrusion widths and XY arcs at 20 pixels/mm. Compare
  `--scale 40` for borderline cases. Raster contact can vary by a pixel.
  Same-layer motion order, nozzle strikes, support flex, adhesion and
  strength require other evidence. Use by-layer Studio exports with
  FEATURE, LINE_WIDTH, Z_HEIGHT, LAYER_HEIGHT, absolute XY and relative E.
  Check independently stepped supports and custom moves manually.

## Decide and compare

1. Match the flagged XY and layers to the part in Preview. Inspect the
   layers before, during and after attachment, plus travels and both
   bridge anchors. Compare observed camera layers against the planned slice.
2. For an isolated tip, test growing it from the wall, a broader start or
   removable bracing over multiple heights. For tight grooves, favor a ramp,
   orientation change or accessible sacrificial geometry. Preserve fits.
   Avoid zero same-material top gap. Check actual material compatibility
   before suggesting a different interface. See [Bambu supports](https://wiki.bambulab.com/en/software/bambu-studio/support)
   and the [support design chapter](https://github.com/zabaglione/3d-printing-design-skills/blob/37657efaa35d1cfaf6d07b9dd82fced5b7c1280f/skills/design-functional-3d-prints/references/printability-and-supports.md).
3. Report the measured risk, uncertainty and smallest useful comparison.
   Compare revisions at the same raster resolution. Keep successful regions
   as controls. A representative test preserves orientation, tower height,
   neighboring wall, critical surfaces and cooling as closely as practical.
   Log print survival and clean removal separately, with date and method.
