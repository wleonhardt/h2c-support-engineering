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
