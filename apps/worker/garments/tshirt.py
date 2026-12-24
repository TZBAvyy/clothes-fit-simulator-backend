"""T-shirt pattern built only from the listing's measurements."""

import numpy as np
import pygarment as pyg
from scipy.optimize import brentq
from scipy.spatial.transform import Rotation

from garments.placement import Placement

SHOULDER_SLOPE_DEG = 18.0  # template constant, not taken from the wearer
BACK_NECK_DROP_CM = 2.0


def shoulder_drop(m):
    return (m["shoulder_width_cm"] - m["neck_width_cm"]) / 2 * np.tan(np.deg2rad(SHOULDER_SLOPE_DEG))


def armhole_curve(tip, pit):
    """From the armpit up to the shoulder tip, scooped towards the body.

    It leaves the armpit horizontally and reaches the shoulder vertically.
    """
    side = 1.0 if tip[0] > 0 else -1.0
    depth = tip[1] - pit[1]
    inner = min(abs(tip[0]), abs(pit[0]))
    controls = [
        [side * (inner - 1.0), pit[1] + 0.02 * depth],
        [side * (abs(tip[0]) - 1.5), pit[1] + 0.5 * depth],
    ]
    return pyg.CurveEdge(list(pit), list(tip), controls, relative=False)


class TorsoPanel(pyg.Panel):
    def __init__(self, name, m, neck_drop):
        super().__init__(name)
        pit, hem = m["pit_to_pit_cm"] / 2, m["hem_width_cm"] / 2
        shoulder, neck = m["shoulder_width_cm"] / 2, m["neck_width_cm"] / 2
        top = m["length_cm"]
        tip_y = top - shoulder_drop(m)
        pit_y = tip_y - m["armhole_depth_cm"]

        # Neighbouring edges must share the same vertex objects.
        hem_l, pit_l, tip_l, neck_l = [-hem, 0.0], [-pit, pit_y], [-shoulder, tip_y], [-neck, top]
        hem_r, pit_r, tip_r, neck_r = [hem, 0.0], [pit, pit_y], [shoulder, tip_y], [neck, top]

        side_l = pyg.Edge(hem_l, pit_l)
        arm_l = armhole_curve(tip_l, pit_l)
        arm_l.start, arm_l.end = pit_l, tip_l
        shoulder_l = pyg.Edge(tip_l, neck_l)
        # A cubic whose two controls share a height reaches 3/4 of the way down to it.
        dip = top - neck_drop / 0.75
        neckline = pyg.CurveEdge(neck_l, neck_r, [[-0.8 * neck, dip], [0.8 * neck, dip]], relative=False)
        shoulder_r = pyg.Edge(neck_r, tip_r)
        arm_r = armhole_curve(tip_r, pit_r)
        arm_r.start, arm_r.end = pit_r, tip_r
        arm_r.reverse()
        side_r = pyg.Edge(pit_r, hem_r)
        hem_edge = pyg.Edge(hem_r, hem_l)

        self.edges = pyg.EdgeSequence(
            side_l, arm_l, shoulder_l, neckline, shoulder_r, arm_r, side_r, hem_edge
        )
        self.armhole_length = arm_l.length()
        self.interfaces = {
            "side_l": pyg.Interface(self, side_l),
            "side_r": pyg.Interface(self, side_r),
            "shoulder_l": pyg.Interface(self, shoulder_l),
            "shoulder_r": pyg.Interface(self, shoulder_r),
            "armhole_l": pyg.Interface(self, arm_l),
            "armhole_r": pyg.Interface(self, arm_r),
            "neck": pyg.Interface(self, neckline),
        }


def sleeve_cap(cap_height, half_width):
    """Half of a sleeve cap, from its top at the origin to the underarm point."""
    return pyg.CurveEdge(
        [0.0, 0.0],
        [cap_height, -half_width],
        [[0.0, -0.45 * half_width], [cap_height, -0.6 * half_width]],
        relative=False,
    )


def solve_sleeve_cap(armhole_length, sleeve_length, armhole_depth):
    """Find the sleeve width whose cap seam is exactly as long as the armhole."""
    cap_height = min(0.6 * armhole_depth, 0.55 * sleeve_length, 0.6 * armhole_length)
    half_width = brentq(
        lambda b: sleeve_cap(cap_height, b).length() - armhole_length, 0.05 * armhole_length, armhole_length
    )
    return cap_height, half_width


SLEEVE_OVERLAP = 14.0


class SleevePanel(pyg.Panel):
    """Front or back half of a sleeve. `side` is +1 for the wearer's +x arm and -1 for the other."""

    def __init__(self, name, m, armhole_length, side):
        super().__init__(name)
        length, opening = m["sleeve_length_cm"], m["sleeve_opening_cm"]
        self.cap_height, self.half_width = solve_sleeve_cap(armhole_length, length, m["armhole_depth_cm"])
        top, cuff_top = [0.0, 0.0], [side * length, 0.0]
        cuff_bottom, under = [side * length, -opening], [side * self.cap_height, -self.half_width]
        controls = [[0.0, -0.45 * self.half_width], [side * self.cap_height, -0.6 * self.half_width]]
        cap = pyg.CurveEdge(top, under, controls, relative=False)
        cap.reverse()
        overarm = pyg.Edge(top, cuff_top)
        cuff = pyg.Edge(cuff_top, cuff_bottom)
        underarm = pyg.Edge(cuff_bottom, under)
        self.edges = pyg.EdgeSequence(overarm, cuff, underarm, cap)
        self.interfaces = {
            "cap": pyg.Interface(self, cap),
            "overarm": pyg.Interface(self, overarm),
            "underarm": pyg.Interface(self, underarm),
            "cuff": pyg.Interface(self, cuff),
        }

    def place(self, m, placement: Placement, side, z):
        """Start with the arm between the overarm and underarm seams.

        If a seam started inside the arm, it would close through the arm and stay caught there.
        """
        angle = np.deg2rad(placement.arm_angle_deg)
        along, up = np.array([np.cos(angle), -np.sin(angle)]), np.array([np.sin(angle), np.cos(angle)])
        raised = max(m["sleeve_opening_cm"] / 2, placement.arm_half_thickness + 1.5)
        top = np.array(placement.arm_centre) + min(raised, self.half_width / 2) * up
        under = top + self.cap_height * along - self.half_width * up
        # Slide the sleeve along the arm until both ends of its cap clear the torso panel, then back a little.
        # The panels may overlap seen from the front, because they are 5 cm apart in depth. The seam drags the
        # sleeve up the arm, and over a longer way friction stops a long sleeve early and leaves it stretched.
        shift = max(
            m["shoulder_width_cm"] / 2 + 2.0 - top[0], m["pit_to_pit_cm"] / 2 + 2.0 - under[0]
        ) / np.cos(angle)
        x, y = top + (shift - SLEEVE_OVERLAP) * along
        self.rotate_by(Rotation.from_euler("XYZ", [0, 0, -side * placement.arm_angle_deg], degrees=True))
        self.translate_to([side * x, y, z])


class TShirt(pyg.Component):
    def __init__(self, name, measurements, placement: Placement):
        super().__init__(name)
        m = measurements
        self.front = TorsoPanel("torso_front", m, m["neck_drop_cm"])
        self.back = TorsoPanel("torso_back", m, BACK_NECK_DROP_CM)
        for panel, z in ((self.front, placement.front_z), (self.back, placement.back_z)):
            panel.translate_to([0.0, placement.neck_y - m["length_cm"], z])
            panel.set_panel_label("body")

        rules = []
        for part in ("side_l", "side_r", "shoulder_l", "shoulder_r"):
            rules.append((self.front.interfaces[part], self.back.interfaces[part]))
        self.sleeves = {}
        for tag, side in (("r", 1), ("l", -1)):  # torso edges with x > 0 are named "_r"
            halves = {}
            for half, torso, z in (
                ("front", self.front, placement.front_z - 5),
                ("back", self.back, placement.back_z + 5),
            ):
                panel = SleevePanel(f"sleeve_{half}_{tag}", m, torso.armhole_length, side)
                panel.place(m, placement, side, z)
                panel.set_panel_label("arm")
                halves[half] = panel
                rules.append((torso.interfaces[f"armhole_{tag}"], panel.interfaces["cap"]))
            rules.append((halves["front"].interfaces["overarm"], halves["back"].interfaces["overarm"]))
            rules.append((halves["front"].interfaces["underarm"], halves["back"].interfaces["underarm"]))
            self.sleeves[tag] = halves
            setattr(self, f"sleeve_front_{tag}", halves["front"])
            setattr(self, f"sleeve_back_{tag}", halves["back"])
        self.stitching_rules = pyg.Stitches(*rules)

    def measure(self):
        """Read the measurements back from the finished panels, for the accuracy tests."""
        front = self.front.interfaces
        side_l, arm_l = front["side_l"].edges[0], front["armhole_l"].edges[0]
        shoulder_l, shoulder_r = front["shoulder_l"].edges[0], front["shoulder_r"].edges[0]
        side_r = front["side_r"].edges[0]
        points_l = sorted([side_l.start, side_l.end], key=lambda p: p[1])
        points_r = sorted([side_r.start, side_r.end], key=lambda p: p[1])
        tip_l, neck_l = sorted([shoulder_l.start, shoulder_l.end], key=lambda p: p[1])
        tip_r, neck_r = sorted([shoulder_r.start, shoulder_r.end], key=lambda p: p[1])
        sleeve = self.sleeves["l"]["front"].interfaces
        neckline = front["neck"].edges[0]
        lowest = min(p[1] for p in neckline.linearize(40).verts())
        return {
            "pit_to_pit_cm": _distance(points_l[1], points_r[1]),
            "hem_width_cm": _distance(points_l[0], points_r[0]),
            "length_cm": neck_l[1] - points_l[0][1],
            "shoulder_width_cm": _distance(tip_l, tip_r),
            "sleeve_length_cm": sleeve["overarm"].edges[0].length(),
            "sleeve_opening_cm": sleeve["cuff"].edges[0].length(),
            "armhole_depth_cm": tip_l[1] - points_l[1][1],
            "neck_width_cm": _distance(neck_l, neck_r),
            "neck_drop_cm": neck_l[1] - lowest,
            "armhole_seam_cm": arm_l.length(),
            "sleeve_cap_seam_cm": sleeve["cap"].edges[0].length(),
        }


def _distance(a, b):
    return float(np.linalg.norm(np.asarray(a) - np.asarray(b)))
