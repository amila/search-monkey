"""Draw the search-monkey logo: a cartoon monkey seen through a magnifying glass.

    /Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup -P assets/logo/make_logo.py

Writes logo-lens.png next to this file.

Everything is flat unlit shapes in the X/Z plane, seen head on. Shapes are painted in
the order they are drawn: each one sits a little closer to the camera than the last.
"""

import math
from contextlib import contextmanager
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parent

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

INK_WIDTH = 0.075
materials = {}
layer = 0
INK = "231815"
FUR = "A8622F"
SKIN = "FBD7A4"
WHITE = "FFFFFF"
GOLD = "F7C137"
FUR_FAR = "8A4C24"
SKIN_FAR = "E5B784"
BLUSH = "F0917A"
SHINE = "CF8A4C"

frames = [(0.0, 0.0, 1.0, 1)]  # x, z, scale, mirror


@contextmanager
def at(x=0.0, z=0.0, k=1.0, mirror=1):
    """Draw at an offset, scale or mirror image within the current frame."""
    px, pz, pk, pm = frames[-1]
    frames.append((px + x * pk * pm, pz + z * pk, pk * k, pm * mirror))
    yield
    frames.pop()


def place(points):
    dx, dz, k, m = frames[-1]
    return [(dx + x * k * m, dz + z * k) for x, z in points]


def material(hex_colour):
    if hex_colour not in materials:
        rgb = [int(hex_colour[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        mat = bpy.data.materials.new(hex_colour)
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        emit = nodes.new("ShaderNodeEmission")
        emit.inputs["Color"].default_value = (*linear, 1)
        mat.node_tree.links.new(emit.outputs[0], nodes["Material Output"].inputs[0])
        materials[hex_colour] = mat
    return materials[hex_colour]


def mesh(verts, faces, colour):
    """Add flat faces, given as (x, z) points, on top of everything drawn so far."""
    global layer
    layer += 1
    y = -layer * 0.002
    data = bpy.data.meshes.new("shape")
    data.from_pydata([(x, y, z) for x, z in verts], [], faces)
    data.materials.append(material(colour))
    obj = bpy.data.objects.new("shape", data)
    scene.collection.objects.link(obj)


def fill(points, colour):
    mesh(place(points), [list(range(len(points)))], colour)


def stroke(points, width=INK_WIDTH, colour=INK, closed=False):
    """A pen line with round joins and ends."""
    points = place(points)
    width *= frames[-1][2]
    verts, faces = [], []

    def face(corners):
        start = len(verts)
        verts.extend(corners)
        faces.append(list(range(start, len(verts))))

    pairs = list(zip(points, points[1:]))
    if closed:
        pairs.append((points[-1], points[0]))
    r = width / 2
    for (ax, az), (bx, bz) in pairs:
        length = math.hypot(bx - ax, bz - az)
        if length:
            nx, nz = -(bz - az) / length * r, (bx - ax) / length * r
            face([(ax + nx, az + nz), (ax - nx, az - nz), (bx - nx, bz - nz), (bx + nx, bz + nz)])
    for x, z in points:
        face([(x + r * math.cos(a * math.pi / 8), z + r * math.sin(a * math.pi / 8)) for a in range(16)])
    mesh(verts, faces, colour)


def shape(points, colour, width=INK_WIDTH):
    fill(points, colour)
    if width:
        stroke(points, width, closed=True)


def oval(x, z, rx, rz, tilt=0, start=0, end=360, n=96):
    t = math.radians(tilt)
    out = []
    for i in range(n if end - start == 360 else n + 1):
        a = math.radians(start + (end - start) * i / n)
        u, v = rx * math.cos(a), rz * math.sin(a)
        out.append((x + u * math.cos(t) - v * math.sin(t), z + u * math.sin(t) + v * math.cos(t)))
    return out


def smooth(points, closed=False, steps=16):
    """A Catmull-Rom curve through the points."""
    n = len(points)
    out = []
    for i in range(n if closed else n - 1):
        p = [points[(i + k) % n] if closed else points[min(max(i + k, 0), n - 1)] for k in (-1, 0, 1, 2)]
        for s in range(steps):
            t = s / steps
            out.append(tuple(
                0.5 * (2 * p[1][j] + (p[2][j] - p[0][j]) * t
                       + (2 * p[0][j] - 5 * p[1][j] + 4 * p[2][j] - p[3][j]) * t**2
                       + (3 * p[1][j] - p[0][j] - 3 * p[2][j] + p[3][j]) * t**3)
                for j in (0, 1)
            ))
    if not closed:
        out.append(points[-1])
    return out


def limb(points, width, colour):
    path = smooth(points)
    stroke(path, width + INK_WIDTH)
    stroke(path, width - INK_WIDTH, colour)
    if colour == FUR and width > 0.25:
        inner = path[len(path) // 12 : -len(path) // 12]
        stroke([(x, z - width * 0.23) for x, z in inner], width * 0.24, FUR_FAR)
        middle = path[len(path) // 4 : len(path) * 2 // 3]
        stroke([(x, z + width * 0.2) for x, z in middle], 0.05, SHINE)


def head(look=0.16, eyes="open", mouth="grin"):
    """The head, centred on (0, 0). `look` turns the face sideways."""
    with at(z=-1.05):
        shape(oval(1.28, 1.15, 0.44, 0.5), FUR)
        shape(oval(-1.4, 1.15, 0.55, 0.58), FUR)
        shape(oval(-1.47, 1.15, 0.31, 0.36), SKIN, 0.05)
        stroke(oval(-1.47, 1.15, 0.19, 0.24, start=110, end=250, n=24), 0.09, SKIN_FAR)
        stroke(oval(-1.4, 1.15, 0.43, 0.46, start=100, end=160, n=16), 0.06, SHINE)
        for tip, bend in (((-0.45, 2.55), (-0.2, 2.45)), ((0.08, 2.72), (-0.08, 2.5)), ((0.55, 2.52), (0.22, 2.48))):
            shape(smooth([(-0.24, 2.0), bend, tip, (bend[0] + 0.2, bend[1] - 0.12), (0.26, 2.0)], steps=12), FUR)
        shape(smooth(
            [(0, 2.25), (0.85, 2.02), (1.25, 1.35), (1.22, 0.75), (1.38, 0.4), (0.85, -0.05),
             (0, -0.2), (-0.85, -0.05), (-1.38, 0.4), (-1.22, 0.75), (-1.25, 1.35), (-0.85, 2.02)],
            True), FUR, 0.09)
        fill(smooth([(-1.2, 1.38), (-1.17, 0.75), (-1.32, 0.4), (-0.83, 0.0), (-0.1, -0.15), (-0.7, 0.2),
                     (-1.08, 0.5), (-0.98, 0.9), (-1.05, 1.4)], True), FUR_FAR)
        stroke(smooth([(-0.98, 1.72), (-0.72, 1.98), (-0.3, 2.11)]), 0.1, SHINE)
        stroke([(-1.07, 1.52), (-1.06, 1.55)], 0.1, SHINE)
        with at(x=look):
            shape(smooth(
                [(0, 1.62), (0.45, 1.93), (0.93, 1.6), (0.93, 1.0), (1.02, 0.45), (0.6, 0.05), (0, -0.04),
                 (-0.6, 0.05), (-1.02, 0.45), (-0.93, 1.0), (-0.93, 1.6), (-0.45, 1.93)], True), SKIN, 0.055)
            stroke(smooth([(-0.92, 0.44), (-0.58, 0.13), (0, 0.04), (0.58, 0.13), (0.92, 0.44)]), 0.085, SKIN_FAR)
            stroke(smooth([(0.55, 1.77), (0.76, 1.64), (0.83, 1.42)]), 0.065, "FFF0D8")
            for side in (-1, 1):
                if eyes == "wink" and side == 1:
                    stroke(smooth([(0.16, 1.15), (0.42, 1.34), (0.68, 1.15)]), 0.095)
                else:
                    shape(oval(side * 0.4, 1.19, 0.31, 0.39, side * -6), WHITE, 0.06)
                    shape(oval(side * 0.36 + look * 0.55, 1.09, 0.17, 0.22), INK, 0)
                    shape(oval(side * 0.36 + look * 0.55 + 0.06, 1.18, 0.062, 0.072), WHITE, 0)
                # Brows: raised when cheerful, pulled down in the middle when busy
                inner, outer = (1.56, 1.83) if eyes == "focus" else (1.68, 1.69)
                middle = (inner + outer) / 2 + (0 if eyes == "focus" else 0.11)
                stroke(smooth([(side * 0.18, inner), (side * 0.42, middle), (side * 0.68, outer)]), 0.095)
                shape(oval(side * 0.79, 0.55, 0.16, 0.1), BLUSH, 0)
                shape(oval(side * 0.1, 0.66, 0.04, 0.052, side * 30), INK, 0)
            if mouth == "grin":
                upper = smooth([(-0.52, 0.48), (-0.2, 0.39), (0.2, 0.39), (0.52, 0.48)])
                lower = smooth([(0.52, 0.48), (0.3, 0.14), (0, 0.04), (-0.3, 0.14), (-0.52, 0.48)])
                fill(upper + lower[1:-1], "7A2622")
                fill(smooth([(-0.24, 0.13), (0, 0.23), (0.24, 0.13), (0, 0.06)], True), BLUSH)
                stroke(upper + lower[1:-1], 0.065, closed=True)
                for side in (-1, 1):
                    stroke([(side * 0.47, 0.55), (side * 0.57, 0.42)], 0.05)
            else:
                if mouth == "tongue":
                    shape(smooth([(0.08, 0.34), (0.2, 0.08), (0.38, 0.06), (0.42, 0.36)]), BLUSH, 0.055)
                stroke(smooth([(-0.42, 0.42), (-0.05, 0.28), (0.3, 0.33), (0.52, 0.5)]), 0.07)


def hat():
    """A deerstalker, placed on a head centred on (0, 0)."""
    tweed, dark = "B89A6A", "8F744C"
    for side in (-1, 1):
        shape(smooth([(side * 0.7, 0.95), (side * 1.45, 0.82), (side * 1.62, 0.62), (side * 1.05, 0.66)], True), dark)
    crown = smooth([(-1.2, 0.82), (-0.98, 1.45), (-0.4, 1.82), (0.4, 1.82), (0.98, 1.45), (1.2, 0.82)])
    crown += smooth([(1.2, 0.82), (0.5, 0.98), (-0.5, 0.98), (-1.2, 0.82)])[1:]
    shape(crown, tweed, 0.09)
    for x in (-0.55, 0.0, 0.55):
        stroke(smooth([(x * 1.25, 0.99), (x, 1.45), (x * 0.4, 1.8)]), 0.04, dark)
    stroke(smooth([(-1.0, 1.35), (0, 1.5), (1.0, 1.35)]), 0.04, dark)
    stroke(smooth([(-0.85, 1.3), (-0.62, 1.58), (-0.3, 1.7)]), 0.08, "D8BE8E")
    shape(smooth([(-0.95, 0.9), (0, 1.12), (0.95, 0.9), (0.55, 0.82), (0, 0.9), (-0.55, 0.82)], True), dark)
    shape(oval(0, 1.86, 0.16, 0.11), dark)


def logo():
    """The whole logo is a magnifying glass, with the face inside it."""
    cx, cz = -0.3, 0.35
    limb([(1.3, -1.25), (2.65, -2.6)], 0.75, "4A4350")
    stroke([(1.95, -1.72), (2.55, -2.32)], 0.1, "8B8494")
    shape(oval(cx, cz, 2.85, 2.85, n=180), GOLD, 0.11)
    shape(oval(cx, cz, 2.45, 2.45, n=180), "BDE6F5", 0.09)
    with at(cx, 0.0, 1.18):
        head(0.1)
        hat()
    stroke(oval(cx, cz, 2.18, 2.18, start=112, end=158, n=24), 0.16, WHITE)
    stroke(oval(cx, cz, 2.18, 2.18, start=166, end=176, n=8), 0.16, WHITE)


cam_data = bpy.data.cameras.new("cam")
cam_data.type = "ORTHO"
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
cam.rotation_euler = (math.pi / 2, 0, 0)

scene.render.engine = "CYCLES"
scene.cycles.samples = 64
scene.cycles.filter_width = 1.2
scene.render.film_transparent = True
scene.view_settings.view_transform = "Standard"
scene.render.image_settings.color_mode = "RGBA"


scene.render.resolution_x = scene.render.resolution_y = 1024
cam_data.ortho_scale = 6.9
cam.location = (0, -20, 0)

logo()
scene.render.filepath = str(OUT / "logo-lens.png")
bpy.ops.render.render(write_still=True)
