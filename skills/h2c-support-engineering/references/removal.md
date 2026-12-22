# Will the support come out?

Reviewed 2026-12-22. Use these checks to choose a comparison. Confirm the
material pair and effective settings on the saved plate in Bambu Studio.

## Locate the obstruction

For each `removal_checks` entry, open `sample_layer` at `sample_xy_mm`.
Follow the support through `support_layers` to `roof_layer`. Inspect each
slot under that roof. The analyzer aggregates `projected_mm2` across the
roof and the smallest `min_slot_mm` can occur away from the reported probe.

| Finding | What to verify | Smallest useful comparison |
|---|---|---|
| `potentially_trapped` | Can a fragment leave at another height or angle? | Try a local escape opening or a different orientation. Recheck the closing span and both anchors. |
| `restricted` or `unknown` | Follow the tool tip, jaws and handle through the approach, grip and withdrawal. Identify the first piece to remove. | Compare a reachable break line or split the support into pieces that clear the lip. |
| `accessible` but material remains | Can a real fragment pass? Look for side scuffing, roof residue or a damaged lip. | For side fusion, compare more XY clearance. For roof bonding, inspect the vertical interface below. |

A clear probe path does not guarantee release. The [Prusa support guide](https://help.prusa3d.com/article/support-material_1698)
explains how lateral separation trades contact area for easier removal.
Use it for geometry reasoning and verify generated paths in Studio.

## Separate backing from bonding

For an elevated start at the same location, compare `starts[].backing.gap_mm`
with the requested top gap. Check `interface_pct` and the first deposited
lines. A missing backing record leaves the gap unknown. A slot's total
height cannot substitute for the distance from support to model.

- If the underside fused, compare a larger top gap while holding interface
  spacing fixed. If it sagged, check whether the first lines cross open
  channels and compare closer interface lines at the same gap. Confirm the
  reslice actually changed the local paths. Check tiny isolated starts for
  loss of backing before accepting easier release.
- [Boaventura et al. (2025)](https://doi.org/10.1590/1517-7076-RMAT-2025-0688)
  found strong bonding at zero gap in their PLA trials. Treat this as a
  reason to test gap separately, without transferring their optimum to PETG.
- [Bacciaglia et al. (2026)](https://doi.org/10.1108/RPJ-01-2026-0011)
  measured easier release alongside lower tensile strength with PLA
  interfaces under PETG on a single-head system. Verify compatibility for
  the exact filaments and nozzle assignments. Test required strength
  separately before relying on a mixed interface for a functional part.

## Make the comparison representative

Keep a control. Reproduce the lip, blocked approach, roof, neighboring
walls, support height, orientation and cooling. A cut face that creates a
new exit invalidates a removal test. Change one variable and compare the
same location after slicing. Record the date, plate digest, material,
setting and observed gap. Score print survival, tool access, residue,
surface damage and fit separately. Leave unobserved outcomes unknown.
