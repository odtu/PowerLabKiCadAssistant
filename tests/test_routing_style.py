"""check_routing (patches/kicad-mcp.patch): how tracks are drawn, which DRC doesn't judge.

The maintainer's screenshots of a hand-routed board: a run drawn as one slanted line, a short
kink before a pad, 90-degree corners on JTAG lines, two same-net pads side by side joined by a
loop, GND pads connected solid. Run with KiCad's Python, like the other tests:

    "C:\\Program Files\\KiCad\\10.0\\bin\\python.exe" -m unittest discover -s tests -v
"""

import math
import os
import unittest

from test_mcp_issues import load, patch_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def seg(net, a, b, layer="F.Cu", width=0.15):
    return {"net": net, "layer": layer, "a": a, "b": b, "width": width, "id": f"{a}{b}"}


def pad(pid, net, at, half=0.3, axis=None, big=False):
    ref, num = pid.split(".")
    return {"id": pid, "net": net, "ref": ref, "pad": num, "at": at, "half": half, "axis": axis, "big": big}


def pad_at_for(pads, size=None):
    """A pad holds a point within its half size (square pads); long pads take `size`."""
    def pad_at(net, layer, p):
        for d in pads:
            hx, hy = (size or {}).get(d["id"], (d["half"], d["half"]))
            if d["net"] == net and abs(p[0] - d["at"][0]) <= hx + 1e-9 and abs(p[1] - d["at"][1]) <= hy + 1e-9:
                return d["id"]
        return None
    return pad_at


class RoutingStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rc = load("python/commands/routing_check.py")

    def kinds(self, segments, pads=(), vias=(), zones=(), size=None):
        return [f["kind"] for f in self.rc.analyse(segments, vias, pads, zones, pad_at_for(pads, size))]

    def test_wired_in(self):
        patch = patch_text()
        self.assertIn('+    "check_routing",', patch)  # TypeScript tool
        self.assertIn('+      "check_routing",', patch)  # registry
        self.assertIn('+            "check_routing": self._handle_check_routing,  # PowerLab patch', patch)

    def test_only_0_45_90_degrees(self):
        self.assertEqual(self.kinds([seg("A", (0, 0), (10, 3))]), ["off_angle"])  # 16.7 degrees
        for b in ((10, 0), (0, 10), (7, 7), (-7, 7)):
            self.assertEqual(self.kinds([seg("A", (0, 0), b)]), [])
        self.assertEqual(self.rc.off_45(46.0), 1.0)

    def test_turned_parts_lend_their_axes(self):
        # A leg of a round board turned 125.5 degrees: its gate track runs at 35.5 degrees,
        # which is 90 degrees in the leg's frame. Not slanted; the same run far from the leg is.
        a = math.radians(-35.5)  # 35.5 degrees up on screen, y pointing down
        run = [seg("GATE_AH", (0, 0), (3 * math.cos(a), 3 * math.sin(a)))]
        leg = [pad("Q1.4", "GATE_AH", (0.5, 0.0))]
        leg[0]["rot"] = (-125.5) % 360.0
        self.assertEqual(self.kinds(run, leg), [])
        self.assertEqual(self.kinds(run), ["off_angle"])
        far = [dict(leg[0], at=(30.0, 30.0))]
        self.assertEqual(self.kinds(run, far), ["off_angle"])

    def test_corners_sharper_than_45_degrees(self):
        square = [seg("TDI", (0, 0), (5, 0)), seg("TDI", (5, 0), (5, 5))]
        found = self.rc.analyse(square, [], [], [], None)
        self.assertEqual([f["kind"] for f in found], ["corner"])
        self.assertIn("90-degree corner", found[0]["detail"])
        self.assertEqual(found[0]["link"], "kicad:at=5,0")
        chamfered = [seg("TDI", (0, 0), (5, 0)), seg("TDI", (5, 0), (6, 1)), seg("TDI", (6, 1), (6, 6))]
        self.assertEqual(self.kinds(chamfered), [])
        # a corner at a via or a pad is where the track changes layer or ends: not judged
        self.assertEqual(self.kinds(square, vias=[{"net": "TDI", "at": (5, 0)}]), [])

    def test_a_jog_is_a_kink_a_chamfer_isnt(self):
        # the maintainer's DRV_SDI: a short piece at another angle before the run goes on
        jog = [seg("SDI", (0, 0), (5, 0)), seg("SDI", (5, 0), (5.2, 0.4)), seg("SDI", (5.2, 0.4), (10, 0.4))]
        self.assertIn("kink", self.kinds(jog))  # its bends are sharp corners too
        sliver = [seg("SDI", (0, 0), (5, 0)), seg("SDI", (5, 0), (5.03, 0.03)), seg("SDI", (5.03, 0.03), (10, 0.03))]
        self.assertEqual(self.kinds(sliver), ["kink"])
        # a clean 45/45 dog-leg shifting a run into a fine-pitch pin is drawn on purpose
        dogleg = [seg("SDI", (0, 0), (5, 0)), seg("SDI", (5, 0), (5.3, 0.3)), seg("SDI", (5.3, 0.3), (10, 0.3))]
        self.assertEqual(self.kinds(dogleg), [])
        chamfer = [seg("SDI", (0, 0), (5, 0)), seg("SDI", (5, 0), (5.4, 0.4)), seg("SDI", (5.4, 0.4), (5.4, 5))]
        self.assertEqual(self.kinds(chamfer), [])

    def test_same_net_neighbours_joined_the_long_way(self):
        pads = [pad("C1.1", "+3V3", (0, 0)), pad("U1.4", "+3V3", (2.5, 0))]
        loop = [seg("+3V3", (0, 0), (0, -4)), seg("+3V3", (0, -4), (2.5, -4)), seg("+3V3", (2.5, -4), (2.5, 0))]
        found = self.rc.analyse(loop, [], pads, [], pad_at_for(pads))
        self.assertEqual([f["kind"] for f in found].count("detour"), 1)
        detour = next(f for f in found if f["kind"] == "detour")
        self.assertEqual((detour["path"], detour["direct"]), (10.5, 2.5))
        self.assertIn("connect them directly", detour["detail"])
        self.assertEqual(self.kinds([seg("+3V3", (0, 0), (2.5, 0))], pads), [])
        # through a via and back on the other layer counts too
        via = [seg("+3V3", (0, 0), (0, -3)), seg("+3V3", (0, -3), (2.5, -3), layer="B.Cu"),
               seg("+3V3", (2.5, -3), (2.5, 0))]
        vias = [{"net": "+3V3", "at": (0, -3)}, {"net": "+3V3", "at": (2.5, -3)}]
        self.assertIn("detour", self.kinds(via, pads, vias))

    def test_a_rail_feeding_pads_in_turn_is_fine(self):
        # A bus along a row of caps: far pairs are joined through the T-junctions, which is
        # how a rail is drawn, not a detour.
        pads = [pad(f"C{i}.1", "+5V", (i * 3.0, 0)) for i in range(1, 6)] + [pad("U1.1", "+5V", (15.0, 20.0))]
        bus = [seg("+5V", (3, -1), (15, -1), width=0.5)]
        bus += [seg("+5V", (i * 3.0, -1), (i * 3.0, 0), width=0.5) for i in range(1, 6)]
        bus += [seg("+5V", (15, -1), (15, 20), width=0.5)]
        self.assertNotIn("detour", self.kinds(bus, pads))
        # ... but a cap on that rail fed round a loop next to its neighbour is
        pads.append(pad("C9.1", "+5V", (4.5, 0)))
        bus += [seg("+5V", (3, -1), (3, -5)), seg("+5V", (3, -5), (4.5, -5)), seg("+5V", (4.5, -5), (4.5, 0))]
        self.assertIn("detour", self.kinds(bus, pads))

    def test_a_single_link_round_the_houses(self):
        pads = [pad("U4.30", "ENC_B", (0, 0)), pad("R5.2", "ENC_B", (12, 0))]
        far = [seg("ENC_B", (0, 0), (0, 6)), seg("ENC_B", (0, 6), (12, 6)), seg("ENC_B", (12, 6), (12, 0))]
        self.assertIn("detour", self.kinds(far, pads))
        bent = [seg("ENC_B", (0, 0), (2, 2)), seg("ENC_B", (2, 2), (10, 2)), seg("ENC_B", (10, 2), (12, 0))]
        self.assertNotIn("detour", self.kinds(bent, pads))  # a 45-degree way round an obstacle

    def test_pad_entry_at_the_centre(self):
        pads = [pad("C5.1", "VBUS", (0, 0), half=0.4)]
        off = [seg("VBUS", (0.35, 0.35), (3, 0.35))]
        self.assertEqual(self.kinds(off, pads), ["pad_entry"])
        self.assertEqual(self.kinds([seg("VBUS", (0, 0), (3, 0))], pads), [])
        # along a long QFP pad towards its centre is fine
        qfp = [pad("U4.36", "TCK", (0, 0), half=0.15, axis=0.0)]
        size = {"U4.36": (0.75, 0.15)}
        self.assertEqual(self.kinds([seg("TCK", (-0.7, 0), (-3, 0))], qfp, size=size), [])
        self.assertEqual(self.kinds([seg("TCK", (-0.7, 0.1), (-0.7, 3))], qfp, size=size), ["pad_entry"])
        # a joint between two pieces of a track that starts at the centre isn't where it ends
        out = [seg("TCK", (0, 0), (-0.6, 0)), seg("TCK", (-0.6, 0), (-1.6, 1.0))]
        self.assertEqual(self.kinds(out, qfp, size=size), [])

    def test_gnd_pours_use_thermal_reliefs(self):
        zones = [{"net": "GND", "layer": "B.Cu", "solid": True, "rule_area": False, "at": (1, 2)},
                 {"net": "GND", "layer": "In1.Cu", "solid": False, "rule_area": False, "at": (0, 0)},
                 {"net": "+48V_DC", "layer": "F.Cu", "solid": True, "rule_area": False, "at": (0, 0)},
                 {"net": "", "layer": "F.Cu", "solid": True, "rule_area": True, "at": (0, 0)}]
        self.assertEqual(self.kinds([], zones=zones), ["solid_gnd"])

    def test_nets_filter_and_order(self):
        segments = [seg("A", (0, 0), (10, 3)), seg("B", (0, 0), (10, 3))]
        found = self.rc.analyse(segments, [], [], [], None, {"nets": ["B"]})
        self.assertEqual([f["net"] for f in found], ["B"])
        self.assertEqual(self.rc.KIND_ORDER[0], "detour")
        self.assertTrue(math.isclose(self.rc.turn((0, 0), (1, 0), (1, 1)), 90.0))


class RoutingRulesTextTests(unittest.TestCase):
    """The rules and the review skills carry what the screenshots showed."""

    def read(self, name):
        with open(os.path.join(ROOT, "skills", name, "SKILL.md"), encoding="utf-8") as f:
            return f.read()

    def test_lab_rules(self):
        folder = os.path.join(ROOT, "skills", "powerlab-pcb-design-rules")
        rules = ""
        for name in ("layout.md", "fab-and-drc.md"):  # the skill's parts (#119)
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                rules += f.read()
        self.assertIn("**Straight pieces only at 0°, 45° and 90°; bends at 45° or as arcs.**", rules)
        self.assertIn("**Arcs are fine anywhere and preferred on high-speed traces**", rules)
        self.assertIn("**Same-net pads next to each other connect directly**", rules)
        self.assertIn("**Parallel runs stay parallel.**", rules)
        self.assertIn("**GND pours and planes use thermal reliefs**", rules)
        self.assertIn("**Exception, a switching converter's power stage:**", rules)
        self.assertIn("| Default | 0.15 mm | 0.2 mm | 0.3 / 0.6 |", rules)  # signals at 0.15 mm
        self.assertIn('`preset: "powerlab"`', rules)  # Board Setup itself, not only .kicad_dru
        self.assertIn("Pad_D1.5mm_Drill0.8mm", rules)  # small test points
        self.assertIn("`check_routing`", rules)

    def test_converter_gnd_pads_connect_solid(self):
        # "GND always on spokes" put a buck IC's exposed pad on them, against the handbook.
        self.assertIn('`edit_component` with `padConnections`, e.g. `{"9": "solid"}`', self.read("powerlab-autoroute"))
        for skill in ("powerlab-autoroute", "powerlab-design-review"):
            self.assertIn("`spoked_power_gnd`", self.read(skill))
        for skill in ("powerlab-autoroute", "powerlab-visual-review"):
            self.assertNotIn("GND always does", self.read(skill))
            self.assertNotIn("never solid", self.read(skill))

    def test_reviews_measure_the_routing(self):
        self.assertIn("**Routing, measured.** `check_routing`", self.read("powerlab-design-review"))
        self.assertIn("**measure with `check_routing`**", self.read("powerlab-visual-review"))


class PowerStageTests(unittest.TestCase):
    """spoked_power_gnd: which GND pads belong to a converter's power stage."""

    @classmethod
    def setUpClass(cls):
        cls.ps = load("python/commands/power_stage.py")

    @staticmethod
    def part(ref, *pads):
        """pads: (number, net, x, y[, area[, more]])"""
        return {"ref": ref, "pads": [dict({"number": p[0], "net": p[1], "at": (p[2], p[3]), "fn": "", "tht": False,
                                           "area": p[4] if len(p) > 4 else 1.0,
                                           "joins": {"F.Cu": "thermal"} if "GND" in p[1] else {}},
                                          **(p[5] if len(p) > 5 else {})) for p in pads]}

    def buck(self):
        p = self.part
        return [
            p("U1", ("1", "GND", 0, 0), ("2", "/VIN", 0, 1), ("3", "/SW", 3, 0), ("4", "/EN", 0, 2),
              ("5", "Net-(U1-VCC)", 3, 2), ("9", "GND", 1.5, 1, 7.0), ("9", "GND", 1.5, 1.5, 0.25, {"tht": True})),
            p("L1", ("1", "/SW", 5, 0, 6.0), ("2", "+5V", 9, 0, 6.0)),
            p("C1", ("1", "/VIN", -2, 0), ("2", "GND", -2, 1)),
            p("C2", ("1", "+5V", 11, 0), ("2", "GND", 11, 2)),
            p("C3", ("1", "Net-(U1-VCC)", 4, 3), ("2", "GND", 4, 4)),  # the IC's own supply
            p("C4", ("1", "/SW", 3, 1), ("2", "/BST", 3, 2)),  # bootstrap
            p("C5", ("1", "+5V", 60, 0), ("2", "GND", 60, 1)),  # at a load far away
            p("C6", ("1", "+5V", 12, 4), ("2", "GND", 12, 6, 2.0, {"tht": True})),  # electrolytic
            p("U2", ("1", "+5V", 20, 0), ("2", "GND", 20, 1)),  # a load on the output
        ]

    def refs(self, parts):
        return {f["ref"]: f["pads"] for f in self.ps.spoked(parts)}

    def test_the_ic_and_its_input_and_output_capacitors(self):
        self.assertEqual(self.refs(self.buck()), {"U1": ["1", "9"], "C1": ["2"], "C2": ["2"]})

    def test_solid_pads_are_fine(self):
        parts = self.buck()
        for part in parts:
            for pad in part["pads"]:
                pad["joins"] = {layer: "solid" for layer in pad["joins"]}
        self.assertEqual(self.ps.spoked(parts), [])

    def test_boost(self):
        p = self.part
        parts = [p("U1", ("1", "GND", 0, 0), ("2", "/SW", 1, 0), ("3", "/HV", 2, 0, 1.0, {"fn": "VOUT"})),
                 p("L1", ("1", "+3V3", -3, 0, 4.0), ("2", "/SW", -1, 0, 4.0)),
                 p("C1", ("1", "+3V3", -4, 0), ("2", "GND", -4, 1)),
                 p("C2", ("1", "/HV", 4, 0), ("2", "GND", 4, 1))]
        self.assertEqual(set(self.refs(parts)), {"U1", "C1", "C2"})

    def test_not_a_converter(self):
        small = self.buck()  # an RF or filter inductor
        for pad in small[1]["pads"]:
            pad["area"] = 0.3
        self.assertEqual(self.refs(small), {})
        mcu = self.buck()  # an MCU with a converter inside
        mcu[0]["pads"] += self.part("U1", *[(str(n), f"/IO{n}", 0, n) for n in range(10, 50)])["pads"]
        self.assertEqual(self.refs(mcu), {})
        bead = self.buck()  # an LC filter: capacitors on both sides, no switch node
        bead.append(self.part("C9", ("1", "/SW", 4, 1), ("2", "GND", 4, 2)))
        self.assertEqual(self.refs(bead), {})

    def test_the_finding_names_the_fix(self):
        rc = load("python/commands/routing_check.py")
        found = rc.analyse([], [], [], spoked=self.ps.spoked(self.buck()))
        self.assertEqual({f["kind"] for f in found}, {"spoked_power_gnd"})
        self.assertIn("edit_component padConnections", found[0]["detail"])
        self.assertEqual(rc.analyse([], [], [], params={"nets": ["/SW"]}, spoked=self.ps.spoked(self.buck())), [])


if __name__ == "__main__":
    unittest.main()
