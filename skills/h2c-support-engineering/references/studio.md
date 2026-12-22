# From Studio settings to deposited paths

Checked 2026-12-22 against Bambu Studio v02.09.02.65. Followed the installed
[H2C Standard preset](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/resources/profiles/BBL/process/0.20mm%20Standard%20%40BBL%20H2C.json)
through its `inherits` chain and compared support keys in sliced G-code headers.
The linked source definitions are pinned to that release. Recheck other builds.

## Establish what changed

1. Match the plate hash and Studio version. Read header values as job context.
   Preserve lists, zeroes and automatic values. Treat missing fields as unknown.
   A child preset may inherit a setting it never mentions.
2. Reopen the saved project. Check Global and Objects settings, modifiers,
   painted areas and blockers at the flagged XY. A header alone cannot resolve
   local overrides or tell which spool ran.
3. Compare one change at a time. Reslice and inspect the actual paths on both
   sides of each interface. Record the setting, layer range, observed path
   change and remaining physical test separately.

Use `comparison.profile_changes` to separate header changes from changes
to the geometry. Use each `interface_gaps` entry’s zero-based
`start_index` to retrieve its patch from `starts`. For example, a requested 0.28 mm gap and 0.24 mm measured gap
give a delta of −0.04 mm. Inspect the individual layer heights before
assuming a setting was lost. A missing entry can also mean that only
support body paths were found under the patch.

## Select a check

| Symptom | Studio controls | Evidence to compare |
|---|---|---|
| Missing backing | `enable_support`, `support_type`, `support_threshold_angle`, `support_on_build_plate_only`, [bridge exclusion](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/libslic3r/PrintConfig.cpp#L2798-L2804) | Check automatic versus painted placement. Trace the first support path to its base. For a skipped span inspect both anchors and use `--span-layer` even without bridge tags. |
| Sag or fused underside | [Top and bottom Z gaps](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/libslic3r/PrintConfig.cpp#L6612-L6637), `independent_support_layer_height` | Compare `support_top_z_distance` with `backing.gap_mm` beneath a start. Measure the bottom gap separately where support begins on model. Check actual Z steps, especially with a prime tower, which disables independent support heights in this release. |
| Sparse or difficult-to-release roof | [Interface settings](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/libslic3r/PrintConfig.cpp#L6653-L6740) | Check top layer count, pattern and spacing against `interface_pct` at the same XY. Zero line spacing requests solid coverage. It says nothing about Z clearance. Verify support base and interface filament assignments separately. Zero leaves the filament selection at its default. Check the current material at the interface. |
| Support between lips | `support_object_xy_distance` and [placement constraints](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/libslic3r/PrintConfig.cpp#L6556-L6593) | Inspect the gap beside the wall and the grip and withdrawal path through the entire slot. Wider lateral clearance may leave an edge without backing. Recheck that edge. |
| Slender tree | [Branch and wall controls](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/libslic3r/PrintConfig.cpp#L6933-L7015) | First confirm tree mode. Branch angle limits reach, diameter angle controls taper, and wall count `-1` means automatic. Compare the minimum deposited area, neck layer, rise between merges and tip contact. Check removal again if the branch grows wider. |

Report geometric changes as measurements. Verify adhesion, sag and removal on
the physical part before treating a setting as a successful calibration.
