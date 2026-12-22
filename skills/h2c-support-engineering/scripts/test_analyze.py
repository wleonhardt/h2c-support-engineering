"""Synthetic geometry tests."""

import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

from analyze import analyze, main, open_plate


def line(x, end, role="Outer wall", y=10):
    return f"; FEATURE: {role}\nG1 X{x} Y{y}\nG1 X{end} E.1\n"


def layer(z, height, moves):
    return f"; CHANGE_LAYER\n; Z_HEIGHT: {z}\n; LAYER_HEIGHT: {height}\n{moves}"


def plate(*layers):
    return ("G90\nM83\n; LINE_WIDTH: 0.4\n" + "".join(layers)).encode()


def scan(data):
    return analyze(io.BytesIO(data))


class TestPaths(unittest.TestCase):
    def test_preprint_exit_code_preserves_report(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plate.gcode"
            base = layer(0.2, 0.2, line(1, 5))
            path.write_bytes(plate(base, layer(0.4, 0.2, line(10, 11))))
            for args, expected in (([], 0), (["--fail-on-review"], 2)):
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main([str(path), *args]), expected)
                self.assertEqual(json.loads(output.getvalue())["flagged_layers"], [2])
            path.write_bytes(plate(base))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(path), "--fail-on-review"]), 0)

    def test_slender_support_on_model(self):
        # A simplified version of the rear support on the hanging bin.
        base = layer(0.2, 0.2, line(5, 23))
        tower = []
        for i in range(1, 101):
            role = "Support interface" if i > 97 else "Support"
            moves = line(8, 20, role) + "G1 Y13 E.1\nG1 X8 E.1\nG1 Y10 E.1\n"
            tower.append(layer(round(0.4 + i * 0.2, 2), 0.2, moves))
        data = plate(base, *tower)
        for scale in (20, 40):
            report = analyze(io.BytesIO(data), scale)
            self.assertEqual(report["elevated_starts"], 0)
            self.assertEqual(report["flagged_layers"], [2])
            (run,) = report["slender_supports"]
            self.assertEqual((run["start"], run["last"]), (2, 101))
            self.assertEqual((run["bottom_mm"], run["rise_mm"]), (0.4, 20))
            self.assertAlmostEqual(run["max_width_mm"], 3.4, delta=0.1)
            self.assertAlmostEqual(run["xy_mm"][0], 14, delta=0.1)
        self.assertFalse(scan(plate(base, *tower[:-1]))["slender_supports"])
        self.assertFalse(scan(data.replace(b"Y13 ", b"Y17 "))["slender_supports"])

    def test_diagonal_support_with_interleaved_model_layers(self):
        moves = "; FEATURE: Support\nG1 X10 Y10\nG1 X20 Y20 E.2\n"
        seq = []
        for i in range(80):
            seq += [
                layer(i * 0.25 + 0.125, 0.125, line(1, 4)),
                layer(i * 0.25 + 0.25, 0.25, moves),
            ]
        (run,) = scan(plate(*seq))["slender_supports"]
        self.assertEqual((run["start"], run["last"]), (2, 160))
        self.assertLess(run["max_width_mm"], 0.6)
        # A missing support layer or a sideways jump breaks the run.
        self.assertFalse(scan(plate(*seq[:79], *seq[80:]))["slender_supports"])
        seq[79] = layer(10, 0.25, line(30, 40, "Support"))
        self.assertFalse(scan(plate(*seq))["slender_supports"])

    def test_variable_height_gap_and_join(self):
        main = line(1, 3)
        tip = line(7, 7.4)
        data = plate(
            layer(0.2, 0.2, main + line(6, 9, "Support interface")),
            layer(0.32, 0.12, main + line(11, 13, "Support")),
            layer(0.4, 0.08, main + tip),
            layer(0.48, 0.08, main + tip),
            layer(0.6, 0.12, line(1, 8)),
        )
        s = scan(data)["starts"][1]
        self.assertEqual((s["start"], s["join"], s["isolated_layers"]), (3, 5, 2))
        self.assertEqual(
            s["backing"],
            {"layer": 1, "gap_mm": 0.12, "overlap_pct": 100, "interface_pct": 100},
        )
        self.assertEqual(s["flags"], ["small_start"])

    def test_ignore_travel_wipe_brim_and_nearby_support(self):
        data = plate(
            layer(
                0.2,
                0.2,
                line(7, 8, "Brim")
                + line(1, 3)
                + line(9, 11, "Support")
                + "G1 X8 Y10 E-.3\n",
            ),
            layer(0.4, 0.2, line(1, 3) + line(7, 8) + line(4, 6, "Prime tower")),
        )
        report = scan(data)
        self.assertEqual(report["elevated_starts"], 1)
        self.assertEqual(report["brim_moves"], 1)
        s = report["starts"][1]
        self.assertIsNone(s["backing"])
        self.assertIsNone(s["join"])
        self.assertIn("no_recent_backing", s["flags"])

    def test_continuous_split_and_bridge(self):
        data = plate(
            layer(0.2, 0.2, line(1, 10)),
            layer(0.4, 0.2, line(1, 3) + line(8, 10)),
            layer(0.6, 0.2, line(1, 10, "Bridge")),
        )
        self.assertEqual(scan(data)["elevated_starts"], 0)

    def test_arc_direction_and_relative_extrusion(self):
        for cmd, expected in (("G2", 11.27), ("G3", 8.73)):
            moves = f"; FEATURE: Outer wall\nG1 X2 Y10\n{cmd} X6 Y10 I2 J0 E.2\n"
            s = scan(plate(layer(0.2, 0.2, moves)))["starts"][0]
            self.assertAlmostEqual(s["xy_mm"][1], expected, delta=0.1)
            self.assertGreater(s["first_mm2"], 2.3)

    def test_support_only_layer_and_no_older_model(self):
        data = plate(
            layer(0.2, 0.2, line(1, 6, "Support transition")),
            layer(0.3, 0.1, line(1, 6, "Support interface")),
            layer(0.5, 0.1, line(1, 6)),
        )
        s = scan(data)["starts"][0]
        self.assertFalse(s["bed"])
        self.assertEqual(s["backing"]["layer"], 2)
        self.assertIn("no_older_join", s["flags"])

    def test_invalid_input(self):
        data = plate(layer(0.2, 0.2, line(1, 5)))
        for wrong in (
            b"",
            data.replace(b"M83", b"M82"),
            data.replace(b"G90", b"G91"),
            data.replace(b"Outer wall", b"Something else"),
            b"; total layer number: 2\n" + data,
            data + layer(0.1, 0.1, line(1, 3)).encode(),
        ):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                scan(wrong)

    def test_plate_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.3mf"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("3D/3dmodel.model", "mesh only")
            with self.assertRaises(ValueError), open_plate(path, None):
                pass
            with zipfile.ZipFile(path, "a") as z:
                for i in (1, 2):
                    z.writestr(f"Metadata/plate_{i}.gcode", str(i))
            for pick in (None, 3):
                with self.assertRaises(ValueError), open_plate(path, pick):
                    pass
            with open_plate(path, 2) as (stream, _):
                self.assertEqual(stream.read(), b"2")
