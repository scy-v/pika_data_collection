"""Visual parts for the Pika tools and the 0619 platform. Dimensions here are mm."""

from collections import defaultdict
import xml.etree.ElementTree as ET

import numpy as np
import trimesh as tm

# Linear RGB for the local studio. Approximate finishes sampled by part, not camera exposure.
PALETTE = {
    "graphite": ".091 .096 .103",
    "grip": ".059 .063 .070",
    "rubber": ".026 .029 .035",
    "slider": ".16 .17 .19",
    "steel": ".56 .56 .535",
    "rail": ".74 .72 .66",
    "optics": ".014 .037 .049",
    "indicator": ".06 .64 .36",
    "mark": ".83 .84 .86",
    "red": ".79 .037 .035",
    "plate": ".34 .45 .56",
    "socket": ".035 .042 .056",
    "port": ".034 .23 .59",
    "rim": ".27 .30 .33",
    "enamel": ".83 .793 .704",
}


class Finish:
    """Combine parts with the same finish into a single visual per link."""

    def __init__(self):
        self.parts = defaultdict(list)

    def add(self, key, mesh, center=(0, 0, 0), rotation=None):
        if rotation is not None:
            mesh.vertices = mesh.vertices @ rotation.T
        mesh.apply_translation(center)
        self.parts[key].append(mesh)

    def box(self, key, center, size):
        self.add(key, tm.creation.box(size), center)

    def disk(self, key, center, radius, length, axis=0):
        rotation = np.roll(np.eye(3), axis - 2, axis=0)
        self.add(key, tm.creation.cylinder(radius, length, sections=32), center, rotation)

    def save(self, link, dest, prefix):
        for key, parts in self.parts.items():
            name = prefix + "_" + key
            path = f"meshes/finishes/{name}.stl"
            (dest / path).parent.mkdir(parents=True, exist_ok=True)
            tm.util.concatenate(parts).apply_scale(0.001).export(dest / path)
            visual = ET.SubElement(link, "visual", name=link.get("name") + "_" + key)
            ET.SubElement(ET.SubElement(visual, "geometry"), "mesh", filename=path)
            mat = ET.SubElement(visual, "material", name="finish_" + key)
            ET.SubElement(mat, "color", rgba=PALETTE[key] + " 1")


# Single-line lettering on the camera panel and outer pad chamfer.
STROKES = {
    "P": ["0003232101"],
    "I": ["1013"],
    "K": ["0003", "230120"],
    "A": ["00032320", "0121"],
    "G": ["230300202111"],
    "L": ["030020"],
    "E": ["23030020", "0111"],
    "X": ["0023", "0320"],
}


def lettering(finish, word, center, right, up, unit):
    u, v = np.array(right), np.array(up)
    for i, letter in enumerate(word):
        for path in STROKES[letter]:
            xy = np.array(list(map(int, path))).reshape(-1, 2)
            points = center + unit * (
                (xy[:, :1] + i * 3 - (3 * len(word) - 1) / 2) * u + (xy[:, 1:] - 1.5) * v
            )
            for a, b in zip(points, points[1:]):
                bar = tm.creation.cylinder(radius=0.155 * unit, segment=[a, b], sections=8)
                finish.add("red" if letter == "X" else "mark", bar)


def body(finish, sense):
    # The camera cluster points along local +X in both supplied CAD models.
    x, z = (-12.5, 73.38) if sense else (62, 74.01)
    for y in (-9, 9):
        finish.disk("steel", (x - 0.55, y, z - 28), 4.6, 1.2)
        finish.disk("rubber", (x + 0.16, y, z - 28), 3.95, 0.45)
        finish.disk("optics", (x + 0.45, y, z - 28), 2.8, 0.35)
    finish.disk("rubber", (x + 0.4, 0, z), 9, 1)
    finish.disk("rim", (x + 1.25, 0, z), 7.5, 0.7)
    finish.disk("rubber", (x + 2.2, 0, z), 6.9, 1.3)
    finish.disk("optics", (x + 6.43, 0, z), 3.1, 0.28)
    for angle in np.deg2rad([30, 55, 80, 100, 125, 150, 210, 235, 305, 330]):
        finish.disk("mark", (x + 0.17, 13 * np.cos(angle), z + 13 * np.sin(angle)), 0.49, 0.5)
    lettering(finish, "PIKA", [x + 0.28, 0, z - 44], [0, 1, 0], [0, 0, 1], 1.52)
    # Highlight bolts on the rail and a small status lens.
    rail_x, rail_z = (9.3, 0) if sense else (84.8, 0.63)
    for y in np.arange(-97.5, 100, 15):
        finish.disk("rim", (rail_x - 0.15, y, rail_z), 1.58, 0.38)
        finish.disk("socket", (rail_x + 0.08, y, rail_z), 0.79, 0.25)
    if sense:
        finish.disk("rim", (-54.8, 0, 16), 7.6, 3)
        finish.disk("indicator", (-56.4, 0, 16), 6.55, 0.9)
        finish.disk("rubber", (-57, 0, 16), 5.4, 0.8)
        finish.box("port", (-57.55, 0, 16), (1, 6, 2))
        lettering(finish, "AGILEX", [-56.45, 0, 31], [0, -1, 0], [0, 0, 1], 1.2)
    else:
        finish.disk("indicator", (x + 0.25, -13, z - 10), 0.97, 0.55)


def fasteners(finish, x, y, z, spacing=6.5):
    for dy in (-spacing, spacing):
        for dz in (-6, 6):
            finish.disk("steel", (x, y + dy, z + dz), 1.92, 1.2)
            finish.disk("rim", (x + 0.63, y + dy, z + dz), 0.81, 0.2)


def finger(finish, sense, left):
    sign = 1 if left else -1
    x, y, z = (87, -21.44, -14.56 * sign) if sense else (78, -30.1, -5.8)
    fasteners(finish, 22.5 if sense else 13.25, 8.5 * sign if sense else 0, z)
    theta = np.deg2rad(10)
    u = np.array([np.cos(theta), -sign * np.sin(theta), 0])
    n = np.array([np.sin(theta), sign * np.cos(theta), 0])
    lettering(finish, "AGILEX", [x, y * sign, z] + n * 0.4, -sign * u, [0, 0, 1], 1.76)


def tools(robot, dest, sense=False):
    for link in robot.findall("link"):
        name = link.get("name")
        base = name == "base_link" if sense else name.endswith("_pika_gripper_base")
        pad = name.endswith("gripper_add_2") if sense else "_pika_finger_" in name
        if not (base or pad):
            if sense and name.endswith("gripper_add_1"):
                finish = Finish()
                left = name.startswith("left")
                fasteners(finish, 17.45, 6 if left else -6, -13 if left else 8, 5)
                finish.save(link, dest, name)
            if sense or name.endswith("_pika_adapter"):
                key = "grip" if "_hand_" in name else "slider" if "link" in name else "graphite"
                for mat in link.findall("visual/material"):
                    if mat.get("name") in ("finish_steel", "finish_rim"):
                        continue
                    mat.set("name", "finish_" + key)
                    mat.find("color").set("rgba", PALETTE[key] + " 1")
            continue
        original = link.find("visual")
        source = dest / original.find("geometry/mesh").get("filename")
        link.remove(original)
        finish = Finish()
        mesh = tm.load_mesh(source)
        pieces = sorted(mesh.split(only_watertight=False, repair=False), key=lambda m: -m.area)
        # These assemblies were exported as a single STL. Identify the continuous guide by span.
        for part in pieces:
            part.apply_scale(1000)
            span = part.extents
            key = "graphite" if base else "grip"
            if span[1] > 210:
                key = "rail"
            elif span.max() < 7:
                key = "steel"
            elif pad and span.max() < 35:
                key = "slider"
            elif base and sense and span[2] < 85 and span[0] > 55:
                key = "grip"
            elif base and span.max() < 38:
                key = "rubber"
            elif base and not sense and span[0] < 8 and span[1] > 50:
                key = "rim"
            if len(part.faces) > 12500:
                part = part.simplify_quadric_decimation(face_count=12500)
            finish.add(key, part)
        if base:
            body(finish, sense)
        else:
            finger(finish, sense, "left" in source.name)
        finish.save(link, dest, source.stem)


def platform(foot, dest):
    f = Finish()
    visual = foot.find("visual[@name='chassis']")
    chassis = tm.load_mesh(dest / visual.find("geometry/mesh").get("filename"))
    foot.remove(visual)
    for part in chassis.split(only_watertight=False, repair=False):
        part.apply_scale(1000)
        x, y, z = part.bounds.mean(axis=0)
        key = "enamel"
        if part.bounds[1, 2] < 185 and abs(x) > 200 and abs(y) > 190:
            key = "rubber"
        elif abs(y) > 355 or (z > 450 and part.extents[0] > 820):
            key = "steel"
        elif z < 190 and part.extents.max() < 130 and abs(x) < 435 and abs(y) < 340:
            key = "socket"
        f.add(key, part)
    # Brushed rating plates, inspection recess and black connectors on the side covers.
    for side in (-1, 1):
        f.box("plate", (0, side * 351.3, 286), (193, 3, 82))
        for x in (-89, 89):
            for z in (252, 320):
                f.disk("steel", (x, side * 353, z), 2, 1, 1)
        f.box("rim", (0, side * 352, 173), (112, 5, 51))
        f.box("socket", (0, side * 355, 173), (98, 3, 36))
        f.box("rubber", (0, side * 357, 179), (81, 2, 12))
        for x in (-246, 246):
            f.disk("rubber", (x, side * 381, 317), 17, 34, 1)
    for axis in (-1, 1):
        x = axis * 451
        f.box("plate", (x, 0, 284), (4, 228, 76))
        for y in (-105, 105):
            for z in (255, 313):
                f.disk("steel", (x + axis * 2.4, y, z), 2.1, 1.6)
        # The STEP lettering was fragmented by decimation. Fit the unlettered
        # fascia over the recess, and keep circular headers on the upper cabinet.
        f.box("enamel", (x, 0, 120), (3.2, 395, 134))
    # STEP cover 145 has two 116 mm vents and a 2 × 3 array of 22.5 mm bores.
    # Place the grille inside the cabinet and the connector flanges outside.
    for y in (-180, 180):
        f.disk("socket", (444, y, 597.5), 61, 3)
        for z in range(-54, 55, 6):
            width = 2 * np.sqrt(58**2 - z**2)
            f.box("graphite", (446, y, 597.5 + z), (0.8, width, 1.8))
    for y in (-25, 25):
        for z in (547.5, 597.5, 647.5):
            f.disk("rubber", (450, y, z), 15.5, 4)
            f.disk("socket", (453, y, z), 13, 3)
            if z == 647.5:
                f.box("steel", (455, y, z), (1.5, 15, 7))
                f.box("rubber", (456, y, z), (1, 13, 5.6))
                f.box("port", (456.6, y, z + 1), (0.6, 12, 2.3))
            else:
                f.disk("rubber", (455, y, z), 9, 2)
                f.disk("rim", (456.2, y, z), 5, 0.8)
    # Top plate fasteners and mushroom emergency stop, no external cables.
    for side in (-1, 1):
        for x in (-389, -225, 0, 225, 389):
            f.disk("steel", (x, side * 318, 760), 6, 1.6, 2)
            f.disk("rim", (x, side * 318, 761), 2.6, 0.6, 2)
    for z, r, h, key in [
        (763, 18, 7, "rim"),
        (777, 13, 23, "steel"),
        (789, 13, 5, "red"),
        (796, 21, 11, "red"),
    ]:
        f.disk(key, (-395, 0, z), r, h, 2)
    f.save(foot, dest, "chassis")
