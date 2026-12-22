# H2C Support Engineering

Review a **sliced Bambu Studio plate** before printing or investigate a failed print. The analyzer reads the actual extrusion and travel paths, identifies layers and XY locations to inspect, and compares revisions. It runs locally and never controls a printer.

Use it as a standalone command or copy the [skill directory](skills/h2c-support-engineering) into your agent’s skills folder. The [skill guide](skills/h2c-support-engineering/SKILL.md) covers the full workflow.

## Quick start

Export a sliced `.gcode.3mf` from Bambu Studio. An STL or unsliced project lacks the toolpaths needed for analysis. Install [uv](https://docs.astral.sh/uv/), then run this from the repository root with your file path.

```sh
uv run skills/h2c-support-engineering/scripts/analyze.py job.gcode.3mf \
  --plate 1 --fail-on-review > report.json
```

Plate numbers start at 1. Select a plate for multi-plate archives. For standalone Bambu Studio `.gcode`, omit `--plate`. The script declares its Python, NumPy and OpenCV requirements for uv.

| Exit | Meaning |
| --- | --- |
| `0` | Scan completed. With `--fail-on-review`, no layers triggered the review list. |
| `1` | Analysis incomplete. Check the error, input file and plate selection. |
| `2` | Scan completed with flagged layers and `--fail-on-review` enabled. The JSON report is ready to inspect. |

**A high-risk prediction can accompany exit 0.** The exit code tracks flagged layers. The prediction is a separate advisory check. Always inspect the relevant paths in Studio Preview.

## Read the report

1. Verify `member`, `sha256`, `layers` and `profile` against the intended job.
2. Start with `prediction.high` and `prediction.watch`. Use `review` and `flagged_layers` to locate individual findings.
3. Inspect the first questionable layer and the layers immediately below it. Change one thing, reslice and compare the paths.

| Question | Evidence in the JSON |
| --- | --- |
| Does a feature start in air or bridge between two anchors? | `starts`, `engineering.first_strokes`, `engineering.bridge` |
| Could the part tip or a support bend? | `balance`, `slender_supports`, `engineering.towers` |
| Does the nozzle travel near a vulnerable edge? | `travel_crossings`, `engineering.local_curl`, `engineering.thermal` |
| Could support get trapped or damage a surface during removal? | `removal_checks`, `interface_gaps`, `access_counts` |

### What changed in v2.4.1

Each scan returns the current `prediction` and the earlier `prediction_v24` for comparison. The current screen tracks maximum tower rise independently of peak flexibility, distinguishes broad elevated walls from isolated supports, scales tipping warnings by model contact area and checks for travel near the unsupported corner itself.

A downgrade to `review` still calls for inspection. These rules have no calibrated failure probabilities. The slice cannot establish actual adhesion, deformation, nozzle contact or support release.

## Compare two slices

Use the same orientation and placement so the locations line up. Supply a **new** PNG filename for each preview.

```sh
uv run skills/h2c-support-engineering/scripts/analyze.py revised.gcode.3mf \
  --plate 1 --compare prior.gcode.3mf --preview review.png \
  --cache "$HOME/.cache/h2c-support" > comparison.json
```

Check `comparison.changes` and `comparison.profile_changes` together. The PNG shows up to six priority locations when findings are available. Add `--span-layer N` to inspect an individual model layer, including untagged spans, balance and travel crossings.

Keep reports, previews, caches and print records private. Optional `--history cases.json` adds similar cases after analysis without changing either prediction. To evaluate future prints, save both predictions and the plate digest before printing, then record completion, support removal and fit separately.

## Guides

- [Bambu Studio settings and overrides](skills/h2c-support-engineering/references/studio.md)
- [Structural checks, prediction thresholds and diagnosis](skills/h2c-support-engineering/references/design.md)
- [Support removal and material choices](skills/h2c-support-engineering/references/removal.md)
- [CarlosZiegler’s companion skills](https://github.com/CarlosZiegler/bambu-h2c-skills/tree/ed9c158f2bc7a8d4cdd5059367321e05a0bc2734) for slicing, troubleshooting, geometry preflight and Blender preparation

## Development

The public tests use synthetic toolpaths and temporary archives. No printer or saved jobs are required.

```sh
scripts=skills/h2c-support-engineering/scripts
uvx ruff check "$scripts"
uvx ruff format --check "$scripts"
uv run --with numpy --with opencv-python-headless python -m unittest discover -s "$scripts" -v
```

[MIT license](LICENSE)
