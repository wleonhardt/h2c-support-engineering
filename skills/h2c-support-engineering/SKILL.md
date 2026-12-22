---
name: h2c-support-engineering
description: Review Bambu Studio H2C supports before printing or after a failure. Scan sliced plates for isolated starts, tall narrow supports, interface gaps and support between lips. Use for PLA or PETG, tower stability, release, hose tips and comparing revisions.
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

## Interpret the measurements

- Read `slender_supports` even when `elevated_starts` is zero. The scanner follows
  connected support, transition and interface paths with XY overlap on
  consecutive support heights. It flags a continuous rise of at least 20 mm
  where the short side of each rotated bounding rectangle stays at or below
  4 mm. These thresholds prompt manual review and do not predict strength.
  `xy_mm` locates the first narrow section. `bottom_mm` is its underside.
  `last` and `top_mm` follow the highest descendant after a split. At a merge
  the longest run continues. A broad layer or loss of contact resets the run.
  The box includes voids. It cannot measure stiffness, real bonding or bracing.
- In Preview inspect the first contact, especially above a slope, then
  follow the support to its roof. Check for thin walls, weak ties, nozzle
  travel across the tip and removal access. Check wide or interrupted
  structures manually too. For a short arch, compare a local blocker and
  verify both anchors and the closing layer. For a long span, retain backing
  and compare a broader base, ties or a different orientation. Compare the
  old and new scans at the same scale and record the remaining physical check.

- Check **base stability** separately. `base_support_components` and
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
  This screen cannot establish bonding or lateral escape.
- `flagged_layers` combines start flags and removal roofs. An empty list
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
