"""Synthetic geometry tests."""

import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

from analyze import (
    analyze,
    compare,
    history_matches,
    main,
    narrow_foundation,
    open_plate,
    predict,
    preview,
)


def line(x, end, role="Outer wall", y=10):
    return f"; FEATURE: {role}\nG1 X{x} Y{y}\nG1 X{end} E.1\n"


def layer(z, height, moves):
    return f"; CHANGE_LAYER\n; Z_HEIGHT: {z}\n; LAYER_HEIGHT: {height}\n{moves}"


def plate(*layers):
    return ("G90\nM83\n; LINE_WIDTH: 0.4\n" + "".join(layers)).encode()


def scan(data):
    return analyze(io.BytesIO(data))


class TestPaths(unittest.TestCase):
    def test_balance_split_rejoin_and_disconnected_neighbor(self):
        feet = line(1, 3) + line(7, 9)
        deck = line(1, 9)
        report = scan(
            plate(
                *(
                    layer(round(i * 0.2, 2), 0.2, m + line(20, 22))
                    for i, m in enumerate((feet, deck, feet, deck), 1)
                )
            )
        )
        body, neighbor = report["balance"]
        self.assertEqual((body["start_index"], neighbor["start_index"]), (0, 2))
        self.assertEqual(body["centroid_mm"][:2], [5, 10])
        self.assertEqual(neighbor["centroid_mm"][:2], [21, 10])
        self.assertAlmostEqual(body["contact_mm2"], 2 * neighbor["contact_mm2"])
        self.assertGreater(body["margin_mm"], 0)

    def test_overhang_and_unconnected_start(self):
        report = scan(
            plate(
                layer(0.2, 0.2, line(1, 2)), layer(0.4, 0.2, line(1, 12) + line(20, 21))
            )
        )
        body, island = report["balance"]
        self.assertLess(body["min_margin_mm"], 0)
        self.assertEqual(body["min_layer"], 2)
        self.assertNotIn("margin_mm", island)

    def test_travel_crossing_clearance(self):
        for lift in (0, 0.4):
            moves = f"G1 Z{0.2 + lift}\nG0 X3 Y8\nG1 Y12\n"
            data = plate(layer(0.2, 0.2, line(1, 5)), layer(0.4, 0.2, moves))
            row = scan(data)["travel_crossings"]["model"]
            self.assertEqual(row["moves"], 1)
            self.assertEqual(row["at_or_below"], int(not lift))
            self.assertEqual(row["min_gap_mm"], lift)
        for move in ("G1 Z.2\nG0 X5 Y12\n", "G0 X3 Y8\nG1 Y12\n"):
            data = plate(layer(0.2, 0.2, line(1, 5)), layer(0.4, 0.2, move))
            self.assertFalse(scan(data)["travel_crossings"])

    def test_one_travel_crosses_two_roles(self):
        data = plate(
            layer(0.2, 0.2, line(1, 5)),
            layer(0.4, 0.2, line(1, 5) + line(7, 9)),
            layer(0.6, 0.2, "G1 Z1\nG0 X11 Y10\nG0 X0 Y10\n" + line(1, 5)),
            layer(0.8, 0.2, line(1, 5)),
        )
        report = analyze(io.BytesIO(data), span_layer=3)
        self.assertEqual(set(report["layer_crossings"]), {"isolated", "model"})
        for row in report["layer_crossings"].values():
            self.assertEqual(row["min_gap_mm"], 0.6)
        self.assertEqual(report["layer_balance"][0]["last"], 3)
        self.assertEqual(report["balance"][0]["last"], 4)

    def test_split_support_keeps_weak_branch_in_either_direction(self):
        base = [
            layer(i / 5, 0.2, line(1, 4) + line(10, 20, "Support"))
            for i in range(1, 100)
        ]
        for weak, strong in [((6, 10.1), (16, 20)), ((19.9, 24), (10, 14))]:
            fork = line(*weak, "Support") + line(*strong, "Support")
            (tips,) = scan(plate(*base, layer(20, 0.2, fork)))["slender_supports"]
            self.assertEqual(tips["last_area_mm2"], tips["min_area_mm2"])
            self.assertAlmostEqual(tips["min_overlap_pct"], 8.51)
            data = plate(
                *base, layer(20, 0.2, fork), layer(20.2, 0.2, line(*strong, "Support"))
            )
            (run,) = scan(data)["slender_supports"]
            self.assertEqual(run["last"], 101)
            self.assertEqual(run["overlap_layer"], 100)
            self.assertAlmostEqual(run["min_overlap_pct"], 8.51)
            self.assertAlmostEqual(run["max_offset_mm"], 6.95)

    def test_travel_after_z_resets(self):
        for before, reset, expected in (
            ("G1 Z.2\n", "G92 Z0\nG1 Z.2\n", 0.2),
            ("G1 Z.2\n", "G92 Z0\nG1 Z.2\nG92 Z1\nG1 Z1.3\n", 0.5),
            ("", "G92 Z0\nG1 Z.2\n", None),
        ):
            report = scan(
                plate(
                    layer(0.2, 0.2, before + line(1, 5)),
                    layer(0.4, 0.2, reset + "G0 X3 Y8\nG1 Y12\n"),
                )
            )
            self.assertEqual(
                report["travel_crossings"].get("model", {}).get("min_gap_mm"), expected
            )

    def test_travel_across_model_and_slender_support(self):
        layers = [
            layer(i / 5, 0.2, line(1, 4) + line(8, 10, "Support"))
            for i in range(1, 101)
        ]
        data = plate(*layers, layer(20.2, 0.2, "G1 Z20.4\nG0 X12 Y10\nG0 X0 Y10\n"))
        rows = scan(data)["travel_crossings"]
        self.assertEqual(set(rows), {"model", "slender_support"})
        for row in rows.values():
            self.assertEqual(row["moves"], 1)
            self.assertEqual(row["min_gap_mm"], 0.4)

    def test_wide_tower_foundation_and_weak_axis(self):
        def square(size):
            return (
                line(10, 10 + size, "Support")
                + f"G1 Y{10 + size} E.1\nG1 X10 E.1\nG1 Y10 E.1\n"
            )

        def tower(base):
            return scan(
                plate(
                    *(
                        layer(i / 5, 0.2, line(1, 4) + square(base if i == 1 else 5))
                        for i in range(1, 101)
                    )
                )
            )

        narrow, broad = tower(5), tower(12)
        self.assertFalse(narrow["slender_supports"])
        self.assertIn("narrow_foundation", narrow["prediction"]["high"])
        self.assertNotIn("narrow_foundation", broad["prediction"]["high"])
        a, b = (r["engineering"]["towers"][0] for r in (narrow, broad))
        self.assertGreater(b["base_mm2"], a["base_mm2"])
        self.assertGreater(a["weak_I_mm4"], 0)
        self.assertEqual(a["flex_index"], b["flex_index"])
        self.assertAlmostEqual(a["flex_index"], 20**3 / (3 * a["weak_I_mm4"]), places=2)

    def test_early_neck_cannot_hide_later_foundation_risk(self):
        def support(i):
            if i == 105:
                return line(10, 15, "Support")
            edge = 20 if i == 1 else 15
            return (
                line(10, edge, "Support") + f"G1 Y{edge} E.1\nG1 X10 E.1\nG1 Y10 E.1\n"
            )

        r = scan(
            plate(*(layer(i / 5, 0.2, line(1, 4) + support(i)) for i in range(1, 181)))
        )
        (tower,) = r["engineering"]["towers"]
        self.assertEqual((tower["layer"], tower["max_rise_layer"]), (105, 180))
        self.assertLess(tower["rise_over_base_width"], 3)
        self.assertGreater(tower["max_rise_over_base_width"], 3)
        self.assertNotIn("narrow_foundation", r["prediction_v24"]["high"])
        self.assertIn("narrow_foundation", r["prediction"]["high"])

    def test_only_broad_elevated_walls_get_foundation_discount(self):
        tower = {
            "base_width_mm": 4,
            "base_mm2": 64,
            "foundation": "elevated",
            "max_rise_over_base_width": 3,
        }
        self.assertFalse(narrow_foundation(tower))
        for change in (
            {"foundation": "bed"},
            {"base_width_mm": 3.99},
            {"base_mm2": 63.99},
        ):
            self.assertTrue(narrow_foundation(tower | change))

    def test_exposure_threshold_preserves_review(self):
        r = scan(plate(layer(0.2, 0.2, line(1, 3))))
        (body,) = r["balance"]
        body.update(margin_mm=-3, centroid_mm=[1, 2, 20])
        for exposure, level in ((1.4999, "watch"), (1.5, "high")):
            body["footing_exposure"] = exposure
            self.assertIn("outside_footing", predict(r)[level])
            self.assertIn("outside_footing", predict(r, legacy=True)["high"])

    def test_curl_crossing_needs_a_nearby_unbacked_turn(self):
        base = layer(0.2, 0.2, line(1, 3, y=1))
        path = "G1 Z.4\n" + line(1, 51, "Overhang wall") + "G1 Y15 E.1\n"
        for x, local in ((1, False), (50, True)):
            r = scan(plate(base, layer(0.4, 0.2, path + f"G0 X{x} Y12\nG0 Y8\n")))
            self.assertEqual("curl_crossing" in r["prediction_v24"]["high"], not local)
            self.assertEqual("curl_crossing" in r["prediction"]["high"], local)
            self.assertEqual("overhang" in r["prediction"]["watch"], not local)
            if local:
                self.assertAlmostEqual(
                    r["engineering"]["local_curl"]["probe_mm"][0], x, delta=0.21
                )

    def test_bridge_direction_and_anchors(self):
        base = layer(0.2, 0.2, line(1, 3) + line(9, 11))
        for x, y, anchors in (
            (1, 11, (True, True)),
            (1, 7, (True, False)),
            (7, 1, (False, True)),
        ):
            report = scan(plate(base, layer(0.4, 0.2, line(x, y, "Bridge"))))
            row = report["engineering"]["bridge"]
            self.assertEqual(
                (row["start_anchor_mm"] > 0, row["end_anchor_mm"] > 0), anchors
            )
            self.assertEqual(row["lead_mm"] == 0, anchors[0])
            self.assertEqual(
                "bridge_end" in report["prediction"]["watch"], not all(anchors)
            )

    def test_first_stroke_and_interface_direction(self):
        base = layer(0.2, 0.2, line(1, 3) + line(6, 10, "Support interface"))
        for move, angle in (("G1 X10 E.1", 0), ("G1 Y13 E.1", 90)):
            data = plate(
                base,
                layer(0.4, 0.2, "; FEATURE: Outer wall\nG1 X8 Y10\n" + move + "\n"),
            )
            (row,) = scan(data)["engineering"]["first_strokes"]
            self.assertEqual(row["interface_angle_deg"], angle)
            self.assertEqual(row["lead_mm"], 0)
            self.assertIsNone(row["speed_mm_s"])

    def test_curl_uses_only_later_travel_and_local_commands(self):
        base = layer(0.2, 0.2, "G1 F600\n" + line(1, 2, y=10.4))
        corner = (
            "M104 S210\nM106 P1 S128\nG1 Z.4\nG1 X1 Y8\nG1 Y12\n"
            + line(1, 3, "Overhang wall")
            + "G1 Y13 E.1\n"
        )
        for after, high in (
            ("", False),
            ("G0 X1 Y12\nG0 Y8\n", True),
            ("G1 Z.8\nG0 X1 Y12\nG0 Y8\n", False),
        ):
            r = scan(plate(base, layer(0.4, 0.2, corner + after)))
            row = r["engineering"]["curl"]
            self.assertEqual(row["turn_deg"], 90)
            self.assertEqual(row["nozzle_c"], 210)
            self.assertEqual(row["fan_command"], 128)
            self.assertEqual(row["flow_mm3_s"], 0.8)
            self.assertGreater(row["revisit_s"], 0)
            self.assertEqual("curl_crossing" in r["prediction"]["high"], high)

    def test_shared_origin_and_unknown_interface(self):
        fork = line(10, 12, "Support") + line(16, 18, "Support")
        base = layer(0.2, 0.2, line(1, 3) + line(5, 7) + line(10, 18, "Support"))
        layers = [layer(i / 5, 0.2, fork + line(7.6, 8)) for i in range(2, 101)]
        e = scan(plate(base, *layers))["engineering"]
        self.assertTrue(e["towers"][0]["shared_origin"])
        self.assertIsNone(e["first_strokes"][0]["interface_angle_deg"])

    def test_support_drift(self):
        data = plate(
            *(
                layer(
                    round(i * 0.2, 2),
                    0.2,
                    line(1, 5) + line(10, 12, "Support", 10 + i * 0.05),
                )
                for i in range(1, 101)
            )
        )
        (run,) = scan(data)["slender_supports"]
        self.assertAlmostEqual(run["max_offset_mm"], 4.95)
        self.assertLess(run["min_overlap_pct"], 100)

    def test_private_history_stays_out_of_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job = root / "job.gcode"
            history = root / "cases.json"
            job.write_bytes(plate(layer(0.2, 0.2, line(1, 5))))
            args = [str(job), "--cache", str(root / "cache")]
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(args), 0)
            digest = json.loads(output.getvalue())["sha256"]
            case = {
                "sha256": digest,
                "material": "PLA",
                "scale": 20,
                "metrics": {"layers": 1},
                "source": "sample",
                "outcome": "private observation",
                "observation": {"completion": "interrupted"},
            }
            history.write_text(json.dumps([case]))
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main([*args, "--history", str(history)]), 0)
            report = json.loads(output.getvalue())
            self.assertTrue(report["cache_hit"])
            self.assertTrue(report["history_matches"][0]["exact_replay"])
            self.assertEqual(report["similar_outcomes"], {})
            self.assertEqual(report["prediction"], scan(job.read_bytes())["prediction"])
            self.assertNotIn(
                "private observation", next((root / "cache").iterdir()).read_text()
            )
            report["profile"]["filament_type"] = "PLA"
            report["sha256"] = "a" * 64
            self.assertFalse(next(history_matches(report, history))["exact_replay"])
            report["layers"] = 2
            self.assertFalse(list(history_matches(report, history)))
            history.write_text(json.dumps([case, case]))
            with self.assertRaises(ValueError):
                list(history_matches(report, history))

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
            self.assertAlmostEqual(run["max_between_junctions_mm"], 20)
            self.assertGreater(run["rise_to_width"], 5)
            self.assertGreater(run["base_model_projection_mm2"], 0)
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

    def test_feature_height_preserves_model_continuity(self):
        wall = line(1, 5)
        bridge = line(10, 12, "Internal bridge")
        extra = "; LAYER_HEIGHT: 0.1\n"
        result = scan(
            plate(layer(0.2, 0.2, wall), layer(0.4, 0.2, wall + extra + bridge))
        )
        self.assertEqual(result["feature_height_layers"], [2])
        self.assertEqual(result["elevated_starts"], 1)
        self.assertEqual(result["review"][0]["xy_mm"], [11, 10])
        self.assertEqual(result["longest_bridge_mm"], 2)

    def test_span_counts_only_unbacked_length(self):
        data = plate(
            layer(0.2, 0.2, line(1, 3) + line(8, 10)),
            layer(0.4, 0.2, line(1, 5, "Bridge") + "G1 X10 E.1\n"),
        )
        self.assertAlmostEqual(scan(data)["longest_bridge_mm"], 4.6, delta=0.1)
        supported = data.replace(
            b"; CHANGE_LAYER\n; Z_HEIGHT: 0.4",
            line(3, 8, "Support").encode() + b"; CHANGE_LAYER\n; Z_HEIGHT: 0.4",
        )
        self.assertEqual(scan(supported)["longest_bridge_mm"], 0)
        untagged = data.replace(b"Bridge", b"Outer wall")
        result = analyze(io.BytesIO(untagged), span_layer=2)
        self.assertEqual(result["longest_bridge_mm"], 0)
        self.assertAlmostEqual(result["layer_span_mm"], 4.6, delta=0.1)
        self.assertAlmostEqual(result["layer_span_end_xy_mm"][0], 7.8, delta=0.1)
        with self.assertRaises(ValueError):
            analyze(io.BytesIO(untagged), span_layer=3)

    def test_removal_paths_keep_review(self):
        floor = line(9, 11)
        ring = line(5, 15, y=5) + "G1 Y15 E.1\nG1 X5 E.1\nG1 Y5 E.1\n"
        for walls, access in [
            (ring, "potentially_trapped"),
            (line(1, 3), "accessible"),
            ("", "unknown"),
            (line(9, 11, y=10.1), "restricted"),
        ]:
            with self.subTest(access=access):
                r = scan(
                    plate(
                        layer(0.2, 0.2, floor),
                        layer(0.4, 0.2, walls + line(9, 11, "Support")),
                        layer(0.6, 0.2, floor),
                    )
                )
                self.assertEqual(r["access_counts"], {access: 1})
                self.assertIn(3, r["flagged_layers"])

    def test_revision_cache_and_local_view(self):
        def run(*args, code=0):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(
                    main(
                        [
                            str(path),
                            "--cache",
                            str(root / "cache"),
                            "--fail-on-review",
                            *map(str, args),
                        ]
                    ),
                    code,
                )
            return json.loads(out.getvalue())

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "new.gcode"
            old = root / "old.gcode"
            image = root / "view.png"
            base = layer(0.2, 0.2, line(1, 4))
            header = b"; total filament weight [g] : 2,3\n; model printing time: 1h; total estimated time: 1h 2m 3s\n"
            old.write_bytes(header + plate(base))
            path.write_bytes(
                header.replace(b"2,3", b"2,4").replace(b"2m", b"3m")
                + plate(base, layer(0.4, 0.2, line(7, 7.4)))
            )
            r = run("--compare", old, "--preview", image, code=2)
            self.assertFalse(r["cache_hit"])
            self.assertEqual(r["comparison"]["delta"]["seconds"], 60)
            self.assertEqual(r["comparison"]["delta"]["grams"], 1)
            self.assertEqual(r["comparison"]["changes"][0]["new"]["layer"], 2)
            self.assertTrue(image.read_bytes().startswith(b"\x89PNG"))
            self.assertGreater(r["preview"][0]["local_area_mm2"], 0)
            hit = run(code=2)
            self.assertTrue(hit["cache_hit"])
            self.assertNotIn("comparison", hit)
            self.assertNotIn("preview", hit)
            self.assertFalse(run("--scale", "30", code=2)["cache_hit"])
            path.write_bytes(plate(base))
            self.assertFalse(run()["cache_hit"])

    def test_open_probe_does_not_hide_enclosed_probe(self):
        top = line(1, 3) + line(9, 11)
        walls = line(5, 15, y=5) + "G1 Y15 E.1\nG1 X5 E.1\nG1 Y5 E.1\n"
        middle = walls + line(1, 3, "Support") + line(9, 11, "Support")
        report = scan(
            plate(layer(0.2, 0.2, top), layer(0.4, 0.2, middle), layer(0.6, 0.2, top))
        )
        (slot,) = report["removal_checks"]
        self.assertGreater(slot["probes"], 1)
        self.assertEqual(slot["access"], "potentially_trapped")
        self.assertGreater(slot["sample_xy_mm"][0], 5)

    def test_pair_nearby_revisions_only_once(self):
        base = layer(0.2, 0.2, line(1, 3))

        def revision(*tips):
            return scan(
                plate(base, layer(0.4, 0.2, "".join(line(x, x + 0.1) for x in tips)))
            )

        before = revision(8, 20)
        after = revision(7.6, 8.4)
        diff = compare(before, after)
        self.assertEqual(len(diff["no_longer_detected"]), 1)
        self.assertEqual(len(diff["changes"]), 2)
        self.assertEqual(sum("new" in c for c in diff["changes"]), 1)
        self.assertFalse(compare(before, before)["changes"])

    def test_damaged_cache_cannot_hide_review(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "job.gcode"
            path.write_bytes(
                plate(layer(0.2, 0.2, line(1, 4)), layer(0.4, 0.2, line(7, 8)))
            )

            def run():
                with redirect_stdout(io.StringIO()) as output:
                    code = main([str(path), "--cache", folder, "--fail-on-review"])
                self.assertEqual(code, 2)
                result = json.loads(output.getvalue())
                self.assertEqual(result["flagged_layers"], [2])
                return result["cache_hit"]

            self.assertFalse(run())
            entry = next(root.glob("*.json"))
            data = json.loads(entry.read_text())
            for bad in (
                "{",
                "null",
                json.dumps({**data, "flagged_layers": []}),
                json.dumps({**data, "starts": []}),
            ):
                entry.write_text(bad)
                self.assertFalse(run())
                self.assertTrue(run())

    def test_preview_uses_island_interior_and_checks_tail(self):
        ring = line(7, 13, y=7) + "G1 Y13 E.1\nG1 X7 E.1\nG1 Y7 E.1\n"
        data = plate(
            layer(0.2, 0.2, line(1, 3) + line(5, 6, "Brim")),
            layer(0.4, 0.2, line(1, 3) + ring + line(9.8, 10.2)),
            layer(0.6, 0.2, line(1, 3)),
            layer(0.8, 0.2, line(1, 3)),
        )
        report = scan(data)
        with tempfile.TemporaryDirectory() as folder:
            png = Path(folder) / "view.png"
            preview(io.BytesIO(data), report, png)
            item = report["preview"][0]
            self.assertEqual(item["xy_mm"], [10, 10])
            self.assertGreater(item["local_area_mm2"], 8)
            self.assertNotEqual(item["seed_xy_mm"], item["xy_mm"])
            with self.assertRaisesRegex(ValueError, "Input changed"):
                preview(io.BytesIO(data + b"; changed tail\n"), report, png)

    def test_closest_revision_pair_precedes_review_order(self):
        def review(*xs):
            return {
                "sha256": "example",
                "review": [{"kind": "start", "xy_mm": [x, 0], "z_mm": 1} for x in xs],
            }

        diff = compare(review(0, 1.2), review(0.5, 0))
        self.assertFalse(diff["no_longer_detected"])
        (change,) = diff["changes"]
        self.assertEqual(change["before"]["xy_mm"], [1.2, 0])
        self.assertEqual(change["after"]["xy_mm"], [0.5, 0])
        tie = compare(review(0, 1), review(0.5))
        self.assertEqual(tie["changes"][0]["before"]["xy_mm"], [0, 0])

    def test_header_changes_preserve_tool_lists_and_missing_fields(self):
        body = plate(layer(0.2, 0.2, line(1, 4)))
        a = scan(
            b"; support_interface_speed = 45,45\n; tree_support_wall_count = -1\n; support_filament = 0\n; arbitrary_name = ignored\n"
            + body
        )
        b = scan(
            b"; support_interface_speed = 45,80\n; support_filament = 0\n; bridge_no_support = 1\n"
            + body
        )
        self.assertEqual(a["profile"]["support_filament"], "0")
        self.assertNotIn("arbitrary_name", a["profile"])
        diff = compare(a, b)
        self.assertEqual(
            diff["profile_changes"],
            {
                "support_interface_speed": {"before": "45,45", "after": "45,80"},
                "tree_support_wall_count": {"before": "-1", "after": None},
                "bridge_no_support": {"before": None, "after": "1"},
            },
        )
        self.assertEqual(diff["changes"], [])

    def test_interface_gap_uses_actual_paths(self):
        model = layer(0.64, 0.2, line(1, 4))
        for role in ("Support", "Support interface"):
            data = plate(layer(0.2, 0.2, line(1, 4, role)), model)
            for raw, delta in (
                ("0.28", -0.04),
                ("0", 0.24),
                ("0.3,0.2", None),
                ("auto", None),
                (None, None),
            ):
                header = (
                    f"; support_top_z_distance = {raw}\n".encode()
                    if raw is not None
                    else b""
                )
                r = scan(header + data)
                if role == "Support":
                    self.assertEqual(r["interface_gaps"], [])
                    continue
                (gap,) = r["interface_gaps"]
                self.assertEqual((gap["layer"], gap["interface_layer"]), (2, 1))
                self.assertEqual(gap["gap_mm"], 0.24)
                self.assertEqual(gap["delta_from_profile_mm"], delta)

    def test_first_layer_excludes_brim_and_support(self):
        model = line(1, 5)
        other = line(7, 9, "Brim") + line(10, 14, "Support")
        plain = scan(plate(layer(0.2, 0.2, model)))
        mixed = scan(plate(layer(0.2, 0.2, model + other)))
        self.assertGreater(mixed["base_support_mm2"], 0)
        self.assertEqual(mixed["base_model_mm2"], plain["base_model_mm2"])
        self.assertEqual(compare(plain, mixed)["delta"]["base_model_mm2"], 0)
        lifted = scan(plate(layer(0.2, 0.2, other), layer(0.4, 0.2, model)))
        self.assertEqual(lifted["base_model_mm2"], 0)

    def test_concentric_starts_have_distinct_gap_records(self):
        ring = line(7, 13, y=7) + "G1 Y13 E.1\nG1 X7 E.1\nG1 Y7 E.1\n"
        data = plate(
            layer(0.2, 0.2, ring.replace("Outer wall", "Support interface")),
            layer(0.4, 0.2, line(9, 11, "Support interface")),
            layer(0.8, 0.2, ring + line(9, 11)),
        )
        r = scan(data)
        gaps = r["interface_gaps"]
        self.assertEqual([g["start_index"] for g in gaps], [0, 1])
        self.assertEqual(gaps[0]["xy_mm"], gaps[1]["xy_mm"])
        self.assertEqual({g["gap_mm"] for g in gaps}, {0.2, 0.4})
        for gap in gaps:
            backing = r["starts"][gap["start_index"]]["backing"]
            self.assertEqual(gap["interface_pct"], backing["interface_pct"])
            self.assertEqual(gap["interface_layer"], backing["layer"])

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
