# H2C Support Engineering

Review a sliced Bambu Studio plate locally for isolated model starts, slender supports and material trapped in narrow gaps. The analyzer reads files offline and never controls a printer. Check flagged layers in Studio Preview before printing.

Copy [the skill directory](skills/h2c-support-engineering) into your agent’s skills folder or run the analyzer directly with [uv](https://docs.astral.sh/uv/).

```sh
uv run skills/h2c-support-engineering/scripts/analyze.py "/path/to/job.gcode.3mf" --plate 1 --fail-on-review
```

[Read the guide](skills/h2c-support-engineering/SKILL.md) for export requirements, exit codes and measurement limits. Review JSON output before sharing it because it includes job metadata.

For slicing, troubleshooting, geometry preflight and Blender preparation, see [CarlosZiegler’s four companion skills](https://github.com/CarlosZiegler/bambu-h2c-skills/tree/ed9c158f2bc7a8d4cdd5059367321e05a0bc2734).

## Development

The tests use synthetic toolpaths and temporary archives. No printer or saved jobs are required.

```sh
scripts=skills/h2c-support-engineering/scripts
uvx ruff check "$scripts"
uvx ruff format --check "$scripts"
uv run --with numpy --with opencv-python-headless python -m unittest discover -s "$scripts" -v
```
