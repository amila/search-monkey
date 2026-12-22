"""Draw the search-monkey logo as a flat cartoon.

    /Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup -P assets/logo/make_logo.py

Writes logo.png (the detective design) next to this file. Add `-- --all` to the command
to also write the other variations as logo-<name>.png.

Everything is flat unlit shapes in the X/Z plane, seen head on. Shapes are painted in
the order they are drawn: each one sits a little closer to the camera than the last.
"""

import math
import sys
from contextlib import contextmanager
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parent

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

INK_WIDTH = 0.075
materials = {}
layer = 0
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


INK = "231815"
FUR = "A8622F"
SKIN = "FBD7A4"
WHITE = "FFFFFF"
RED = "E8503A"
RED_SHADE = "B93625"
GREY = "BFC5CE"
GOLD = "F7C137"
GLASS = "BDE6F5"
TEAL = "2A8C93"
TEAL_DARK = "217279"
FUR_FAR = "8A4C24"
SKIN_FAR = "E5B784"
BLUSH = "F0917A"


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


def rounded(x0, z0, x1, z1, r):
    out = []
    for cx, cz, a in ((x1 - r, z1 - r, 0), (x0 + r, z1 - r, 90), (x0 + r, z0 + r, 180), (x1 - r, z0 + r, 270)):
        out += oval(cx, cz, r, r, start=a, end=a + 90, n=12)
    return out


def limb(points, width, colour):
    path = smooth(points)
    stroke(path, width + INK_WIDTH)
    stroke(path, width - INK_WIDTH, colour)



def badge(rim, back, rays, square=False):
    if square:
        shape(rounded(-3.3, -3.3, 3.3, 3.3, 0.9), rim, 0.1)
        shape(rounded(-3.0, -3.0, 3.0, 3.0, 0.65), back, 0.09)
    else:
        shape(oval(0, 0, 3.32, 3.32, n=180), rim, 0.1)
        shape(oval(0, 0, 3.02, 3.02, n=180), back, 0.09)
    if rays:
        for a in range(0, 360, 30):
            fill([(0, 0)] + oval(0, 0, 2.95, 2.95, start=a, end=a + 15, n=8), rays)


def head(look=0.16, eyes="open", mouth="grin"):
    """The head, centred on (0, 0). `look` turns the face sideways."""
    with at(z=-1.05):
        shape(oval(1.28, 1.15, 0.44, 0.5), FUR)
        shape(oval(-1.4, 1.15, 0.55, 0.58), FUR)
        shape(oval(-1.47, 1.15, 0.31, 0.36), SKIN, 0.05)
        for tip, bend in (((-0.45, 2.55), (-0.2, 2.45)), ((0.08, 2.72), (-0.08, 2.5)), ((0.55, 2.52), (0.22, 2.48))):
            shape(smooth([(-0.24, 2.0), bend, tip, (bend[0] + 0.2, bend[1] - 0.12), (0.26, 2.0)], steps=12), FUR)
        shape(smooth(
            [(0, 2.25), (0.85, 2.02), (1.25, 1.35), (1.22, 0.75), (1.38, 0.4), (0.85, -0.05),
             (0, -0.2), (-0.85, -0.05), (-1.38, 0.4), (-1.22, 0.75), (-1.25, 1.35), (-0.85, 2.02)],
            True), FUR, 0.09)
        with at(x=look):
            shape(smooth(
                [(0, 1.62), (0.45, 1.93), (0.93, 1.6), (0.93, 1.0), (1.02, 0.45), (0.6, 0.05), (0, -0.04),
                 (-0.6, 0.05), (-1.02, 0.45), (-0.93, 1.0), (-0.93, 1.6), (-0.45, 1.93)], True), SKIN, 0.055)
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


def hand(x, z, skin):
    """A hand reaching right, fingers curled down onto the keys."""
    for dx, dz in ((0.14, 0.03), (0.27, 0.0), (0.39, -0.05)):
        limb([(x + dx - 0.12, z + 0.08), (x + dx, z + dz), (x + dx + 0.03, z + dz - 0.17)], 0.15, skin)
    shape(oval(x, z + 0.05, 0.25, 0.18, -10), skin)


def paper(points, lines=5):
    """A sheet; points are bottom left, top left, top right, bottom right."""
    shape(points, WHITE)
    (ax, az), (bx, bz), (cx, cz), (dx, dz) = points
    for i in range(lines):
        t = (i + 1) / (lines + 1)
        left = (bx + (ax - bx) * t, bz + (az - bz) * t)
        right = (cx + (dx - cx) * t, cz + (dz - cz) * t)
        span = 0.6 if i % 3 == 2 else 0.84
        stroke([tuple(l + (r - l) * f for l, r in zip(left, right)) for f in (0.14, span)], 0.055)


def side_typewriter():
    """Seen from the side, keys sloping down to the left. Its base is at z = -1.04."""
    paper([(1.62, 0.1), (1.47, 1.5), (2.3, 1.62), (2.4, 0.15)])
    shape([(0.12, -1.0), (2.42, -1.0), (2.48, -0.2), (2.25, 0.08), (1.35, 0.04), (1.18, -0.3), (0.15, -0.74)], RED, 0.09)
    shape(rounded(0.05, -1.04, 2.5, -0.86, 0.08), RED_SHADE)
    shape(rounded(1.5, -0.62, 2.2, -0.42, 0.05), GOLD, 0.05)
    for i in range(5):
        x, z = 0.27 + i * 0.22, -0.69 + i * 0.094
        stroke([(x + 0.04, z - 0.02), (x - 0.03, z + 0.15)], 0.06)
        shape(oval(x - 0.04, z + 0.17, 0.11, 0.065, 23), WHITE, 0.05)
    shape(rounded(1.38, 0.0, 2.42, 0.25, 0.11), "4A4350")
    shape(oval(2.38, 0.13, 0.2, 0.2), GREY)
    shape(oval(2.38, 0.13, 0.07, 0.07), "4A4350", 0.045)
    limb([(1.48, 0.18), (1.18, 0.38), (1.12, 0.68)], 0.13, GREY)
    shape(oval(1.12, 0.72, 0.1, 0.1), INK, 0)


def front_typewriter():
    """Seen head on, between z = -2.76 and -1.01, without paper."""
    limb([(-1.95, -1.3), (-2.3, -1.05), (-2.32, -0.7)], 0.13, GREY)
    shape(oval(-2.32, -0.66, 0.11, 0.11), INK, 0)
    shape(rounded(-1.95, -1.48, 1.95, -1.1, 0.12), "4A4350")
    for side in (-1, 1):
        shape(rounded(side * 2.0 - 0.16, -1.57, side * 2.0 + 0.16, -1.01, 0.08), GREY)
    shape([(-1.6, -1.38), (1.6, -1.38), (1.9, -2.58), (-1.9, -2.58)], RED, 0.09)
    shape(rounded(-1.98, -2.76, 1.98, -2.48, 0.11), RED_SHADE)
    for count, z in ((8, -1.82), (7, -2.07), (6, -2.32)):
        for i in range(count):
            x = (i - (count - 1) / 2) * 0.36
            shape(oval(x, z - 0.045, 0.14, 0.11), GREY, 0.05)
            shape(oval(x, z, 0.14, 0.11), WHITE, 0.05)


def magnifier(x, z, r, grip):
    """A lens at (x, z) with its handle running to the point `grip`."""
    limb([(x, z), grip], 0.22, "4A4350")
    shape(oval(x, z, r, r), GOLD)
    shape(oval(x, z, r * 0.74, r * 0.74), GLASS, 0.055)
    stroke(oval(x, z, r * 0.48, r * 0.48, start=105, end=165, n=16), r * 0.16, WHITE)


def side_monkey(eyes="open", mouth="grin", near_arm=True):
    """Sitting on the floor (z = -2.15), typing at a typewriter to the right."""
    limb([(-1.85, -1.8), (-2.45, -1.85), (-2.68, -1.25), (-2.5, -0.75), (-2.15, -0.8), (-2.2, -1.1)], 0.27, FUR)
    limb([(-1.25, -1.75), (-0.45, -1.3), (-0.05, -1.95)], 0.36, FUR_FAR)
    shape(oval(0.08, -2.02, 0.3, 0.16), SKIN_FAR)
    limb([(-1.0, -0.85), (-0.45, -1.45), (0.25, -1.42)], 0.32, FUR_FAR)
    hand(0.38, -1.42, SKIN_FAR)
    with at(z=-1.11):
        side_typewriter()
    shape(smooth([(-1.55, -0.6), (-0.95, -0.75), (-0.8, -1.45), (-1.0, -2.0), (-1.75, -2.12),
                  (-2.15, -1.75), (-2.05, -1.05)], True), FUR)
    shape(smooth([(-1.1, -0.82), (-0.9, -1.35), (-0.98, -1.8), (-1.3, -1.9), (-1.42, -1.4),
                  (-1.35, -0.92)], True), SKIN, 0.05)
    with at(-1.12, 0.12, 0.86):
        head(0.16, eyes, mouth)
    limb([(-1.65, -1.88), (-1.0, -1.98), (-0.4, -2.04)], 0.38, FUR)
    shape(oval(-0.3, -2.07, 0.37, 0.18), SKIN)
    if near_arm:
        limb([(-1.55, -0.95), (-1.25, -1.5), (-0.65, -1.63), (0.0, -1.57)], 0.36, FUR)
        hand(0.08, -1.58, SKIN)


def shadow(colour):
    fill(oval(0, -2.18, 2.6, 0.2), colour)


def clatter():
    for a, b in (((0.45, -1.1), (0.5, -0.82)), ((0.78, -1.05), (0.98, -0.8)), ((0.12, -1.1), (0.0, -0.86))):
        stroke([a, b], 0.075, WHITE)


def classic():
    badge(GOLD, TEAL, TEAL_DARK)
    with at(z=0.4):
        shadow("1B5A60")
        side_monkey()
        clatter()


def over_shoulder():
    """Seen from behind, looking back with a wink."""
    badge("2A8C93", "F6B73C", "EFA92B")
    fill(oval(0, -2.05, 2.5, 0.3), "D38F1E")
    paper([(-1.55, -0.1), (-1.75, 1.75), (-0.55, 1.9), (-0.4, -0.05)], 6)
    with at(z=1.2, k=1.15):
        front_typewriter()
    limb([(0.35, -2.0), (1.3, -2.38), (2.15, -2.1), (2.45, -1.55), (2.2, -1.35), (2.05, -1.6)], 0.27, FUR)
    for side in (-1, 1):
        shape(oval(side * 0.95, -2.1, 0.42, 0.22, side * 12), SKIN)
    shape(smooth([(-0.6, -0.55), (0, -0.4), (0.6, -0.55), (0.98, -1.55), (0.8, -2.2), (0, -2.35),
                  (-0.8, -2.2), (-0.98, -1.55)], True), FUR)
    stroke(smooth([(0, -1.35), (0.04, -1.75), (0, -2.05)]), 0.05)
    for side in (-1, 1):
        limb([(side * 0.6, -0.9), (side * 1.15, -1.75), (side * 1.5, -1.6), (side * 1.42, -1.15)], 0.36, FUR)
        shape(oval(side * 1.4, -1.08, 0.29, 0.22, side * -15), SKIN)
        for dx in (-0.15, 0.02, 0.19):
            limb([(side * 1.4 + dx, -1.1), (side * 1.4 + dx, -1.33)], 0.15, SKIN)
        for a, b in (((1.75, -0.85), (1.98, -0.68)), ((1.45, -0.72), (1.52, -0.45))):
            stroke([(side * a[0], a[1]), (side * b[0], b[1])], 0.075, WHITE)
    with at(0, 0.3, 0.9):
        head(0.22, "wink", "grin")


def frantic():
    """Facing left, typing flat out while pages fly."""
    badge("F7C137", "E8624C", "DC543F", square=True)
    for x, z, angle in ((-1.9, 1.55, 24), (1.85, 1.75, -18), (2.2, 0.15, 30)):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        paper([(x + u * c - v * s, z + u * s + v * c) for u, v in
               ((-0.38, -0.5), (-0.38, 0.5), (0.38, 0.5), (0.38, -0.5))], 4)
    with at(z=0.4, mirror=-1):
        shadow("B93F2E")
        side_monkey("focus", "tongue")
        clatter()
        for x, z in ((-0.05, -1.25), (0.3, -1.15)):  # blur of extra fingers
            stroke(oval(x, z, 0.28, 0.2, start=30, end=150, n=16), 0.06, WHITE)
        for dz in (0.0, 0.3):
            stroke(oval(-1.12, 0.3 + dz, 1.5, 1.2, start=132, end=165, n=16), 0.07, WHITE)


def detective():
    """One hand types while the other checks the page through a magnifying glass."""
    badge("F7C137", "34406B", None)
    for x, z, r in ((-1.9, 1.7, 0.09), (-0.2, 2.45, 0.06), (1.0, 2.0, 0.1), (2.3, 1.1, 0.07), (-2.45, 0.6, 0.06)):
        shape([(x, z + r * 2), (x + r / 2, z + r / 2), (x + r * 2, z), (x + r / 2, z - r / 2),
               (x, z - r * 2), (x - r / 2, z - r / 2), (x - r * 2, z), (x - r / 2, z + r / 2)], "FBE29A", 0)
    with at(z=0.4):
        shadow("262F52")
        side_monkey(near_arm=False)
        limb([(-1.55, -0.95), (-0.95, -1.15), (-0.2, -0.95), (0.45, -0.6)], 0.38, FUR)
        magnifier(1.38, -0.05, 0.64, (0.5, -0.66))
        stroke([(1.17, 0.0), (1.6, 0.07)], 0.1)  # the page, enlarged
        stroke([(1.19, -0.2), (1.5, -0.15)], 0.1)
        shape(oval(0.55, -0.62, 0.24, 0.24), SKIN)
        for dz in (0.13, -0.01, -0.15):
            limb([(0.5, -0.66 + dz), (0.76, -0.52 + dz)], 0.14, SKIN)


# Camera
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

designs = {"logo": detective}
if "--all" in sys.argv:
    designs.update({"logo-classic": classic, "logo-over-shoulder": over_shoulder, "logo-frantic": frantic})

for name, draw in designs.items():
    for obj in list(scene.collection.objects):
        if obj.type == "MESH":
            bpy.data.objects.remove(obj)
    layer = 0
    draw()
    scene.render.filepath = str(OUT / f"{name}.png")
    bpy.ops.render.render(write_still=True)
