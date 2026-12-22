# Choose a change from the first sign of failure

Use the actual plate and match `sha256`, object, XY and layer. Locate the
last intact layer and first visible defect. If a camera missed the transition,
report the interval. A pile of loose filament alone cannot distinguish a
failed start from a support that moved later.

## Follow the load path in Studio Preview

| First observation | Evidence to inspect | Smallest useful comparison |
| --- | --- | --- |
| A detail starts loose while its support stays in place | In `starts`, compare `first_mm2`, `backing`, `isolated_layers` and `join`. Follow the first strokes through attachment. A null join can be intentional for separate parts. | Grow a ramp from a neighboring wall or broaden the initial patch. Preserve clearances between moving parts. Check that the change reaches the first stroke. |
| A support bends or separates | In `slender_supports`, inspect its underside, `neck_layer`, any `drop_layer` and the longest run between junctions. Check whether an apparent neck is a split. Trace joined branches to their bases. | Compare a wider foot for a slipping base or a lateral tie for a flexing stem. Check tie removal and the contact scars it would leave. |
| A roof sags after support was blocked | At `bridge_layer`, trace backward from `bridge_end_xy_mm`. For untagged paths, use `--span-layer N` at the first closing layer. Inspect both ends of each crossing and the layers below. | Narrow the blocker until both ends land on stable material. If the stroke starts in air, redesign the leading edge or restore local backing. |
| The model leans while support remains attached to the plate | Compare `base_model_mm2` separately from `base_support_mm2`. Isolate each part in Preview. Trace tall sections down to their feet. Check for a gap where the part merely rests on interface. | Compare an orientation with less overhang beyond the feet, or add a removable brace reaching the bed. Preserve full height when testing tipping. |

For suspected strikes, replay travel moves over the affected XY just before
the first defect. Check for lifted edges, tip motion and tool changes.
Inspect the prime tower separately. A crossing in plan view cannot establish
contact. Record visible movement and keep collision or tipping as hypotheses
until corroborated.

## Interpret the v2.4 prediction

Read `prediction` before consulting outcomes. A high interruption screen
fires for any existing slender run, a tower whose total rise reaches three
base widths, a projected center outside the model footing at final centroid
height of 20 mm or more, a small long-isolated start, or a curl crossing as
defined below. Other prompts are listed under `watch`. Check removal separately
whenever a slot was detected. These are provisional inspection thresholds.
A low screen cannot clear a plate. The original review and exit codes still apply.

Use `engineering` to locate each concern in Preview.

- **Towers.** Follow the largest overlapping parent through contiguous support
  sections. A merge resets the estimated unbraced length. A shared origin
  means multiple descendants occupied one layer, which can include a late fork.
  Check whether they actually brace one another. A bed foot and an elevated
  origin require different inspections. Trace the latter to the underlying
  part. Compare connected base area, short width, offset and the neck below
  the interface. A bounding box can span empty space.
- **Flexibility.** Above 20 mm unbraced and three section widths, compare
  the weakest principal area moment I of occupied pixels. For each origin
  keep the section with greatest L³/(3I), using the local section as a uniform
  cantilever. L²/I at that section is a relative buckling susceptibility.
  Larger values warrant inspection under comparable loads, material and
  restraint. Neither gives actual deflection, strength or a safety factor.
  In particular a narrow fork tip may dominate this estimate.
- **Anchors.** Check the first continuous stroke of each elevated island
  and the tagged bridge stroke with the longest free interval. Compare the
  initial free lead, continuous backing at both ends and the longest free
  run. These use centerline samples over contiguous model or projected
  support within 0.4 mm. A stroke may begin on backing but end in air.
  Near the start, an interface angle near zero suggests parallel paths,
  near 90 degrees suggests crossing paths. A missing direction is inconclusive.
- **Curl and travel.** Inspect the leading candidate among overhang wall
  strokes with a free run of at least one line width. Prioritize later straight
  travel within half a line width of the first free sample, trimming 0.5 mm
  at each travel end. A commanded gap at most 0.05 mm there plus a turn of
  at least 30 degrees anywhere on that stroke triggers the high screen.
  Check the actual corner and crossing together. A long stroke can put them
  far apart. The screen cannot measure curling or verify a collision.
- **Cooling.** The shortest available revisit between model stroke starts in
  the same rounded 1 mm XY cell is tracked for elevated, isolated, bridge
  and overhang paths. Under 2 s prompts inspection. Time uses commanded XY
  distance and feed, chords for arcs, excluding acceleration, waits and swaps.
  Pass delay starts at the stroke origin. Speed and rectangular flow estimate
  use the initial feed, width and layer height. Temperature and fan are raw
  command context (M104/M109 S and M106/M107 P1 or default). Missing values
  remain unknown. Check active tool, actual cooling, and local overrides.

For a retrospective test, save predictions without `--history` before
joining by plate digest. Group revisions of one design together when
evaluating generalization. Keep cancellations for unrelated reasons and
unobserved finishes out of the outcome counts. Record removal separately.

## Verify the change

1. Identify the fit, finish or articulation that must survive. Change one
   feature or setting. Keep an unaffected region as a control.
2. Reopen the saved project, check local overrides, then review the reslice.
   Compare at equal scale. After reorientation, match features manually.
3. Report the old and new layer evidence, any new unsupported span and the
   remaining physical check. For a coupon, keep the relevant anchors, height,
   adjacent walls and tool access. Record print survival, support release
   and final function separately. Leave unobserved outcomes unknown.

## Sources reviewed 2026-12-22

- [Design for functional prints](https://github.com/zabaglione/3d-printing-design-skills/blob/37657efaa35d1cfaf6d07b9dd82fced5b7c1280f/skills/design-functional-3d-prints/references/printability-and-supports.md)
  informs the distinction between starts and spans, protected surfaces and representative tests.
- [Print Tune](https://github.com/line7works/tony-skills/blob/4f8fefc33bc1b431851105852c0f0081c240e405/plugins/print-tune/skills/print-tune/SKILL.md)
  informs the saved-project checks and review of tall auxiliary structures.
  The comparisons above are diagnostic suggestions, without calibrated failure limits.
