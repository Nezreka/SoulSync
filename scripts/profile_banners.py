"""the banner pictures of the profile templates, rendered with blender.

    blender -b -P scripts/profile_banners.py -- <name|all> <out folder> [width] [samples]

every scene is made of code only (no downloaded models or photos), so they can
be changed and rendered again. the app ships them as webp, 2560 wide (quality
80) and 640 (74), in webui/src/routes/player/social/banners. what they show
sits right of the middle: a profile's picture and name cover the left.
"""
import math
import os
import random
import sys

import bpy
from mathutils import Vector

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


# ── the kit ──────────────────────────────────────────────────────────────

def reset(width, samples):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.samples = samples
    s.cycles.use_adaptive_sampling = True
    s.cycles.adaptive_threshold = 0.02
    s.cycles.use_denoising = True
    s.cycles.max_bounces = 8
    s.cycles.sample_clamp_indirect = 6
    s.render.resolution_x = width
    s.render.resolution_y = int(width / 3.2)
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = "PNG"
    s.view_settings.view_transform = "AgX"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            if any(d.type == kind for d in prefs.devices):
                for d in prefs.devices:
                    d.use = d.type == kind
                s.cycles.device = "GPU"
                break
        except Exception:  # noqa: BLE001, S112 - no such card here
            continue
    print("RENDER ON", s.cycles.device, prefs.compute_device_type)
    world = bpy.data.worlds.new("w")
    s.world = world
    world.use_nodes = True
    return s


def sky(colour, strength):
    bg = bpy.context.scene.world.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (*colour, 1)
    bg.inputs[1].default_value = strength


def camera(at, look, lens, focus=None, fstop=None, shift=(0, 0)):
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    bpy.context.collection.objects.link(cam)
    cam.location = at
    cam.rotation_euler = (Vector(look) - Vector(at)).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = lens
    cam.data.shift_x, cam.data.shift_y = shift
    if focus is not None:
        cam.data.dof.use_dof = True
        cam.data.dof.focus_distance = (Vector(focus) - Vector(at)).length
        cam.data.dof.aperture_fstop = fstop
    bpy.context.scene.camera = cam
    return cam


def area(at, look, size, power, colour, size_y=None, spread=180):
    light = bpy.data.lights.new("a", "AREA")
    light.energy, light.color, light.size = power, colour, size
    light.spread = math.radians(spread)
    if size_y:
        light.shape, light.size_y = "RECTANGLE", size_y
    ob = bpy.data.objects.new("a", light)
    ob.location = at
    ob.rotation_euler = (Vector(look) - Vector(at)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(ob)
    return ob


def sun(direction, power, colour, angle=0.6):
    light = bpy.data.lights.new("s", "SUN")
    light.energy, light.color, light.angle = power, colour, math.radians(angle)
    ob = bpy.data.objects.new("s", light)
    ob.rotation_euler = Vector(direction).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(ob)
    return ob


def plain(name, colour, rough=0.5, metal=0.0, coat=0.0, emit=None, power=0.0, sheen=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*colour, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Coat Weight"].default_value = coat
    b.inputs["Sheen Weight"].default_value = sheen
    if emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
        b.inputs["Emission Strength"].default_value = power
    return m


def bumped(m, scale, strength, stretch=(1, 1, 1), detail=6.0, colour_mix=0.0):
    """a little surface: grain for wood and paper, waves for a wet floor"""
    t = m.node_tree
    n, link = t.nodes, t.links.new
    b = n["Principled BSDF"]
    co, mp = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = stretch
    noise, bump = n.new("ShaderNodeTexNoise"), n.new("ShaderNodeBump")
    noise.inputs["Scale"].default_value = scale
    noise.inputs["Detail"].default_value = detail
    bump.inputs["Strength"].default_value = strength
    link(co.outputs["Object"], mp.inputs[0])
    link(mp.outputs[0], noise.inputs["Vector"])
    link(noise.outputs[0], bump.inputs["Height"])
    link(bump.outputs[0], b.inputs["Normal"])
    if colour_mix:
        c = b.inputs["Base Color"].default_value[:3]
        ramp = n.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[1].position = 0.3, 0.72
        ramp.color_ramp.elements[0].color = (*[x * (1 - colour_mix) for x in c], 1)
        ramp.color_ramp.elements[1].color = (*[min(1, x * (1 + colour_mix)) for x in c], 1)
        link(noise.outputs[0], ramp.inputs[0])
        link(ramp.outputs[0], b.inputs["Base Color"])
    return m


def mesh(name, verts, faces, mat, smooth=False):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.materials.append(mat)
    if smooth:
        me.shade_smooth()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    return ob


def box(at, size, mat, rot=(0, 0, 0), bevel=0.0):
    x, y, z = (v / 2 for v in size)
    v = [(-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z), (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)]
    f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    ob = mesh("box", v, f, mat)
    ob.location, ob.rotation_euler = at, rot
    if bevel:
        mod = ob.modifiers.new("b", "BEVEL")
        mod.width, mod.segments = bevel, 3
    return ob


def lathe(profile, mat, turns=256, smooth=True):
    """a profile of (radius, height) turned round z"""
    verts, faces = [], []
    for i in range(turns):
        a = 2 * math.pi * i / turns
        verts += [(r * math.cos(a), r * math.sin(a), z) for r, z in profile]
    k = len(profile)
    for i in range(turns):
        j = (i + 1) % turns
        faces += [(i * k + p, j * k + p, j * k + p + 1, i * k + p + 1) for p in range(k - 1)]
    return mesh("lathe", verts, faces, mat, smooth)


def tube(points, radius, mat, closed=False):
    cu = bpy.data.curves.new("t", "CURVE")
    cu.dimensions, cu.bevel_depth, cu.bevel_resolution, cu.fill_mode = "3D", radius, 4, "FULL"
    sp = cu.splines.new("POLY")
    sp.points.add(len(points) - 1)
    for p, co in zip(sp.points, points, strict=True):
        p.co = (*co, 1)
    sp.use_cyclic_u = closed
    cu.materials.append(mat)
    ob = bpy.data.objects.new("t", cu)
    bpy.context.collection.objects.link(ob)
    return ob


def vinyl_mat(colour=(0.006, 0.006, 0.007), rough=0.3):
    """grooves: light runs along them, so it opens into a fan across the record"""
    m = plain("vinyl", colour, rough, coat=0.0)
    t = m.node_tree
    n, link = t.nodes, t.links.new
    b = n["Principled BSDF"]
    b.inputs["Anisotropic"].default_value = 0.93
    tan = n.new("ShaderNodeTangent")
    tan.direction_type, tan.axis = "RADIAL", "Z"
    link(tan.outputs[0], b.inputs["Tangent"])
    co, sep = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeSeparateXYZ")
    flat, ln = n.new("ShaderNodeCombineXYZ"), n.new("ShaderNodeVectorMath")
    ln.operation = "LENGTH"
    link(co.outputs["Object"], sep.inputs[0])
    link(sep.outputs[0], flat.inputs[0])
    link(sep.outputs[1], flat.inputs[1])
    link(flat.outputs[0], ln.inputs[0])
    r = ln.outputs["Value"]
    noise = n.new("ShaderNodeTexNoise")
    noise.noise_dimensions = "1D"
    noise.inputs["Scale"].default_value = 38
    noise.inputs["Detail"].default_value = 9
    link(r, noise.inputs["W"])
    lo = n.new("ShaderNodeMapRange")
    lo.inputs["From Min"].default_value, lo.inputs["From Max"].default_value = 0.3, 0.7
    lo.inputs["To Min"].default_value, lo.inputs["To Max"].default_value = rough * 0.72, rough * 1.45
    link(noise.outputs[0], lo.inputs[0])
    link(lo.outputs[0], b.inputs["Roughness"])
    bump = n.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = 0.02
    link(noise.outputs[0], bump.inputs["Height"])
    link(bump.outputs[0], b.inputs["Normal"])
    return m


def record(at, rot, label=(0.75, 0.3, 0.08), radius=1.5, vinyl=None, label2=None, hole=True):
    """a 12 inch: bead, grooves with gaps between the songs, run-out, label"""
    vinyl = vinyl or vinyl_mat()
    k = radius / 1.5
    p = [(0.0, 0.011), (0.52, 0.011), (0.55, 0.008)]
    gaps = (0.74, 0.92, 1.08, 1.27)
    r = 0.62
    while r < 1.44:
        near = any(abs(r - g) < 0.008 for g in gaps)
        p.append((r, 0.0075 if near else 0.0105))
        r += 0.008
    p += [(1.455, 0.013), (1.485, 0.015), (1.5, 0.004), (1.5, -0.004), (1.485, -0.015), (0.0, -0.011)]
    disc = lathe([(a * k, z) for a, z in p], vinyl)
    paper = bumped(plain("label", label, 0.55), 60, 0.08)
    parts = [disc, lathe([(0.0, 0.0145), (0.495 * k, 0.0145), (0.5 * k, 0.012)], paper, 128)]
    ring = plain("ring", label2 or tuple(min(1, c * 1.9 + 0.05) for c in label), 0.5)
    for a, w in ((0.455, 0.008), (0.30, 0.006), (0.17, 0.02)):
        parts.append(lathe([((a - w) * k, 0.0151), (a * k, 0.0151)], ring, 128))
    if hole:
        parts.append(lathe([(0.0, 0.0156), (0.037 * k, 0.0156)], plain("hole", (0.002, 0.002, 0.002), 0.9), 48))
    empty = bpy.data.objects.new("record", None)
    bpy.context.collection.objects.link(empty)
    for o in parts:
        o.parent = empty
    empty.location, empty.rotation_euler = at, rot
    return empty


def lights(points, name="lights"):
    """many small lamps in one mesh: (x, y, z, size, colour, power)"""
    groups = {}
    for x, y, z, size, colour, power in points:
        groups.setdefault((colour, round(power, 1)), []).append((x, y, z, size))
    for (colour, power), items in groups.items():
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        t = m.node_tree
        t.nodes.clear()
        e, o = t.nodes.new("ShaderNodeEmission"), t.nodes.new("ShaderNodeOutputMaterial")
        e.inputs[0].default_value, e.inputs[1].default_value = (*colour, 1), power
        t.links.new(e.outputs[0], o.inputs[0])
        m.cycles.emission_sampling = "NONE"
        v, f = [], []
        for x, y, z, w in items:
            i = len(v)
            v += [(x - w, y, z - w), (x + w, y, z - w), (x + w, y, z + w), (x - w, y, z + w)]
            f.append((i, i + 1, i + 2, i + 3))
        mesh(name, v, f, m)


def haze(at, size, density, colour=(1, 1, 1), anis=0.5):
    m = bpy.data.materials.new("haze")
    m.use_nodes = True
    t = m.node_tree
    t.nodes.clear()
    v, o = t.nodes.new("ShaderNodeVolumePrincipled"), t.nodes.new("ShaderNodeOutputMaterial")
    v.inputs["Density"].default_value = density
    v.inputs["Color"].default_value = (*colour, 1)
    v.inputs["Anisotropy"].default_value = anis
    t.links.new(v.outputs[0], o.inputs["Volume"])
    return box(at, size, m)


# ── midnight: a record by the window, the city out of focus ──────────────

def midnight(rnd):
    sky((0.012, 0.022, 0.05), 0.5)
    wood = bumped(plain("wood", (0.05, 0.026, 0.014), 0.32, coat=0.25), 5, 0.12, (0.5, 7, 7), colour_mix=0.7)
    box((0, 1.6, -0.15), (16, 5.2, 0.3), wood, bevel=0.04)
    # dusk behind the city: warm low, blue above
    m = bpy.data.materials.new("dusk")
    m.use_nodes = True
    t = m.node_tree
    t.nodes.clear()
    n, link = t.nodes, t.links.new
    co, sep, ramp = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeSeparateXYZ"), n.new("ShaderNodeValToRGB")
    e, o = n.new("ShaderNodeEmission"), n.new("ShaderNodeOutputMaterial")
    link(co.outputs["Generated"], sep.inputs[0])
    link(sep.outputs[2], ramp.inputs[0])
    link(ramp.outputs[0], e.inputs[0])
    link(e.outputs[0], o.inputs[0])
    e.inputs[1].default_value = 0.55
    el = ramp.color_ramp.elements
    el[0].position, el[0].color = 0.0, (0.16, 0.055, 0.025, 1)
    el[1].position, el[1].color = 1.0, (0.006, 0.016, 0.045, 1)
    for pos, c in ((0.22, (0.26, 0.095, 0.05, 1)), (0.4, (0.07, 0.06, 0.09, 1)), (0.62, (0.014, 0.032, 0.075, 1))):
        k = el.new(pos)
        k.color = c
    mesh("dusk", [(-110, 80, -14), (110, 80, -14), (110, 80, 36), (-110, 80, 36)], [(0, 1, 2, 3)], m)
    amber, white, teal, red = (1.0, 0.5, 0.16), (1.0, 0.82, 0.58), (0.3, 0.78, 0.9), (1.0, 0.14, 0.07)
    dots = []
    for depth, shade, count in ((76, 0.045, 34), (60, 0.022, 26), (46, 0.009, 18)):
        tower = plain("tower", (shade, shade * 1.25, shade * 1.8), 0.9)
        for _ in range(count):
            x, w = rnd.uniform(-70, 70), rnd.uniform(2.0, 6.5)
            h = rnd.uniform(0.5, 6.5) * (1 if rnd.random() < 0.82 else 2.1)
            box((x, depth, -14 + (14 + h) / 2 - 3), (w, 3, 14 + h), tower)
            top = -3 + h
            for _ in range(int(h * w * 0.42)):
                c = rnd.choices((amber, white, teal), (6, 3, 1))[0]
                dots.append((x + rnd.uniform(-w, w) * 0.45, depth - 1.7, top - rnd.uniform(0.3, h + 5),
                             rnd.uniform(0.035, 0.09), c, rnd.choice((6.0, 14.0, 30.0))))
            if h > 11:
                dots.append((x, depth - 1.7, top + 0.5, 0.12, red, 30.0))
    for _ in range(120):
        dots.append((rnd.uniform(-60, 60), rnd.uniform(30, 44), rnd.uniform(-7, -3.2), rnd.uniform(0.05, 0.12),
                     rnd.choices((amber, white, red), (5, 3, 2))[0], rnd.choice((14.0, 30.0))))
    lights(dots)
    # the window's frame, and the record leaning on it
    frame = plain("frame", (0.012, 0.012, 0.014), 0.4)
    box((3.35, 3.9, 3), (0.22, 0.3, 8), frame, bevel=0.02)
    record((1.25, 2.2, 1.47), (math.radians(78), 0, math.radians(-11)), (0.2, 0.065, 0.025))
    sleeve = bumped(plain("sleeve", (0.0035, 0.009, 0.01), 0.75), 90, 0.05)
    box((2.75, 3.0, 1.55), (3.1, 0.05, 3.1), sleeve, (math.radians(-11), 0, math.radians(-7)))
    area((6.5, -2.2, 3.4), (1.2, 2.3, 1.2), 0.4, 170, (1.0, 0.52, 0.22), spread=34)
    area((-5, 3.4, 5), (1, 2, 1), 3.5, 60, (0.25, 0.5, 1.0))
    # dried grass on the left of it
    stem = plain("stem", (0.34, 0.2, 0.09), 0.8)
    for i in range(9):
        lean, h = rnd.uniform(-0.55, 0.5), rnd.uniform(2.1, 3.4)
        x0 = -1.55 + rnd.uniform(-0.05, 0.05)
        pts = [(x0 + lean * (q ** 1.8), 3.0 + 0.1 * i / 9 + 0.12 * q, h * q) for q in (k / 10 for k in range(11))]
        tube(pts, 0.012, stem)
        for q in range(150):
            k = 0.52 + 0.48 * q / 150
            x, y, z = x0 + lean * k ** 1.8, 3.0 + 0.1 * i / 9 + 0.12 * k, h * k
            a, ln = rnd.uniform(0, 6.28), rnd.uniform(0.12, 0.3) * (1.25 - k)* 1.6
            tube([(x, y, z), (x + math.cos(a) * ln * 0.55, y + math.sin(a) * ln * 0.3, z + ln * 0.8),
                  (x + math.cos(a) * ln, y + math.sin(a) * ln * 0.5, z + ln * 0.75)], 0.0045, stem)
    vase = bumped(plain("vase", (0.03, 0.028, 0.027), 0.55), 30, 0.1)
    v = lathe([(0.0, 0.0), (0.3, 0.0), (0.4, 0.25), (0.36, 0.55), (0.16, 0.8), (0.15, 0.95), (0.13, 0.95), (0.13, 0.7)], vase, 96)
    v.location = (-1.55, 3.0, 0)
    camera((-0.4, -8.2, 1.9), (-0.4, 2.2, 1.62), 40, focus=(1.2, 2.1, 1.4), fstop=0.24)
    bpy.context.scene.view_settings.look = "AgX - Medium High Contrast"
    bpy.context.scene.view_settings.exposure = 0.35


# ── sunset vinyl: the record shop at golden hour ──────────────────────────

WARM = ((0.62, 0.16, 0.03), (0.8, 0.36, 0.07), (0.86, 0.62, 0.3), (0.42, 0.07, 0.03), (0.2, 0.08, 0.05),
        (0.9, 0.78, 0.56), (0.55, 0.3, 0.12), (0.12, 0.16, 0.14), (0.3, 0.34, 0.24))


def shop(rnd):
    sky((1.0, 0.42, 0.14), 0.32)
    wall = bumped(plain("wall", (0.62, 0.3, 0.14), 0.85), 3, 0.1)
    box((0, 6.2, 3), (30, 0.2, 10), wall)
    wood = bumped(plain("shelf", (0.24, 0.1, 0.04), 0.4, coat=0.2), 4, 0.1, (0.5, 7, 7), colour_mix=0.6)
    box((0, 1.4, -0.2), (24, 4.4, 0.4), wood, bevel=0.05)
    covers = [bumped(plain(f"cover{i}", c, 0.55), 40, 0.05) for i, c in enumerate(WARM)]
    # shelves full of spines
    for level in (0.35, 2.55, 4.75):
        box((-1, 5.3, level - 0.07), (24, 1.7, 0.14), wood)
        x = -13.0
        while x < 11:
            if rnd.random() < 0.035:
                x += rnd.uniform(0.25, 0.7)
            w = rnd.uniform(0.022, 0.06)
            box((x, 5.3 + rnd.uniform(-0.06, 0.06), level + 0.93), (w, 1.5, rnd.uniform(1.78, 1.88)), rnd.choice(covers),
                (0, rnd.uniform(-0.02, 0.02), 0))
            x += w + 0.004
        for x in (-9, -5, -1, 3, 7):
            box((x, 5.3, level + 1.05), (0.1, 1.7, 2.24), wood)
    # the player on the counter
    box((1.55, 1.5, 0.22), (4.3, 3.5, 0.44), bumped(plain("deck", (0.33, 0.13, 0.05), 0.3, coat=0.5), 4, 0.05, (0.5, 7, 7), colour_mix=0.6), bevel=0.07)
    steel = plain("steel", (0.75, 0.7, 0.62), 0.22, metal=1.0)
    plate = lathe([(0, 0.0), (1.62, 0.0), (1.62, 0.1), (1.58, 0.12), (0, 0.12)], steel, 200)
    plate.location = (1.2, 1.5, 0.44)
    record((1.2, 1.5, 0.585), (0, 0, 0), (0.85, 0.24, 0.03), label2=(0.98, 0.72, 0.36))
    pin = lathe([(0, 0.2), (0.03, 0.18), (0.035, 0.0)], steel, 32)
    pin.location = (1.2, 1.5, 0.58)
    base = lathe([(0, 0.34), (0.2, 0.34), (0.22, 0.3), (0.24, 0.0)], steel, 64)
    base.location = (3.2, 2.6, 0.44)
    tube([(3.2, 2.6, 0.86), (3.24, 2.1, 0.88), (3.12, 1.3, 0.85), (2.72, 0.82, 0.74), (2.35, 0.72, 0.68)], 0.034, steel)
    tube([(3.2, 2.6, 0.86), (3.18, 3.0, 0.86)], 0.085, steel)
    box((2.3, 0.72, 0.66), (0.26, 0.13, 0.09), plain("head", (0.02, 0.02, 0.02), 0.4), (0, 0, 0.25), bevel=0.015)
    # a few sleeves standing about
    for x, y, a, c in ((-5.3, 3.1, 0.22, 3), (-6.3, 3.4, 0.1, 5), (5.5, 3.2, -0.2, 0)):
        box((x, y, 1.5), (3.0, 0.05, 3.0), covers[c], (math.radians(-13), 0, a), bevel=0.01)
        art = record((x + 0.02 * math.sin(a), y - 0.06, 1.5), (math.radians(77), 0, a), WARM[(c + 2) % 9], 0.95,
                     vinyl=covers[(c + 3) % 9], hole=False)
        art.scale = (1, 1, 0.3)
    # low sun through a window with bars
    bars = plain("bars", (0.05, 0.03, 0.02), 0.6)
    for z in (0.6, 2.4, 4.2, 6.0):
        box((-7.4, -3.0, z), (0.16, 9, 0.16), bars)
    for y in (-7, -5, -3, -1, 1):
        box((-7.4, y, 3), (0.16, 0.16, 8), bars)
    sun((1.0, 0.62, -0.42), 10.5, (1.0, 0.5, 0.17), 0.9)
    area((7, -4, 5), (1, 2, 1), 4, 160, (1.0, 0.6, 0.35))
    haze((0, 0, 3), (26, 14, 10), 0.014, (1.0, 0.72, 0.45), 0.55)
    camera((-0.35, -6.6, 3.7), (-0.35, 2.4, 1.05), 40, focus=(1.2, 1.2, 0.6), fstop=0.42)
    bpy.context.scene.view_settings.look = "AgX - Medium High Contrast"
    bpy.context.scene.view_settings.exposure = 0.55


# ── clean light: white on white ───────────────────────────────────────────

def clean(rnd):
    sky((0.88, 0.92, 1.0), 0.5)
    white = plain("white", (0.84, 0.85, 0.87), 0.75)
    v, f = [], []
    rows, turns = 60, 2
    for i in range(rows + 1):
        a = i / rows
        y = -8 + 14 * min(1, a / 0.6) if a < 0.6 else 6 + 1.6 * math.sin((a - 0.6) / 0.4 * math.pi / 2)
        z = 0 if a < 0.6 else 9 * (1 - math.cos((a - 0.6) / 0.4 * math.pi / 2))
        v += [(-22, y, z), (22, y, z)]
    f = [(i * turns, i * turns + 1, i * turns + 3, i * turns + 2) for i in range(rows)]
    mesh("sweep", v, f, white, True)
    pale = vinyl_mat((0.66, 0.69, 0.74), 0.3)
    record((1.7, 2.0, 1.5), (math.radians(80), 0, math.radians(-14)), (0.5, 0.56, 0.62), 1.5, vinyl=pale, label2=(0.93, 0.94, 0.95))
    # sheets of paper, curling
    sheet = plain("sheet", (0.9, 0.905, 0.92), 0.6)
    for k in range(7):
        x0, y0 = -7.5 + k * 1.05 + rnd.uniform(-0.2, 0.2), 3.6 - 0.28 * k
        v, f = [], []
        for i in range(49):
            a = i / 48
            bend = 1.25 * math.sin(a * math.pi * 1.1) * (0.7 + 0.12 * k)
            for j in (0, 1):
                v.append((x0 + bend + 0.3 * j * a, y0 + 1.5 * j, 5.2 * a))
        f = [(i * 2, i * 2 + 1, i * 2 + 3, i * 2 + 2) for i in range(48)]
        ob = mesh("sheet", v, f, sheet, True)
        ob.modifiers.new("t", "SOLIDIFY").thickness = 0.02
    ball = lathe([(0.55 * math.sin(a), 0.55 - 0.55 * math.cos(a)) for a in (math.pi * i / 40 for i in range(41))], plain("ball", (0.8, 0.82, 0.86), 0.25, coat=0.6), 96)
    ball.location = (3.95, 1.0, 0)
    ball2 = lathe([(0.26 * math.sin(a), 0.26 - 0.26 * math.cos(a)) for a in (math.pi * i / 40 for i in range(41))], plain("ball2", (0.35, 0.39, 0.45), 0.3, coat=0.4), 96)
    ball2.location = (0.0, 0.7, 0)
    area((-8, -5, 8), (1.5, 2, 1), 1.7, 1450, (1.0, 0.97, 0.93))
    area((8, -3, 4), (1.5, 2, 1), 5, 160, (0.8, 0.88, 1.0))
    camera((-0.4, -9.4, 2.1), (-0.4, 2, 1.62), 44, focus=(1.6, 1.9, 1.4), fstop=1.0)
    bpy.context.scene.view_settings.view_transform = "Filmic"
    bpy.context.scene.view_settings.look = "None"
    bpy.context.scene.view_settings.exposure = 0.55


# ── neon nights: tubes and a wet floor ────────────────────────────────────

def neon(rnd):
    sky((0.02, 0.008, 0.06), 0.25)
    floor = bumped(plain("floor", (0.012, 0.01, 0.022), 0.1), 1.6, 0.13, (1, 2.4, 1), 4)
    box((0, 14, -0.1), (70, 60, 0.2), floor)
    wall = bumped(plain("wall", (0.03, 0.022, 0.06), 0.5), 2, 0.2)
    box((0, 34, 6), (80, 0.3, 14), wall)
    purple, cyan, pink = (0.42, 0.05, 1.0), (0.02, 0.72, 1.0), (1.0, 0.06, 0.55)

    def glow(c, p):
        return plain("glow", (0, 0, 0), 0.5, emit=c, power=p)
    # doors of light, one behind the other
    for i in range(9):
        y, half = 3.4 + i * 3.1, 4.4
        tall = 4.3
        c = (purple, cyan)[i % 2] if i else purple
        tube([(-half + 1.1, y, 0.03), (-half + 1.1, y, tall), (half + 1.1, y, tall), (half + 1.1, y, 0.03)], 0.045, glow(c, 26 if i else 30))
    for side, c in ((-1, pink), (1, cyan)):
        tube([(side * 10.5 + 1.1, 1, 0.1), (side * 10.5 + 1.1, 32, 0.1)], 0.05, glow(c, 22))
        tube([(side * 10.5 + 1.1, 1, 5.4), (side * 10.5 + 1.1, 32, 5.4)], 0.03, glow(purple, 16))
        for y in range(3, 32, 4):
            box((side * 11.4 + 1.1, y, 3.2), (0.7, 1.4, 6.4), wall, bevel=0.05)
    # the record, ringed with light
    record((1.1, 2.1, 1.72), (math.radians(84), 0, math.radians(-9)), (0.3, 0.04, 0.7), 1.5, label2=(0.05, 0.75, 1.0))
    ring = [(1.58 * math.cos(a), 1.58 * math.sin(a), 0) for a in (2 * math.pi * i / 128 for i in range(128))]
    halo = tube(ring, 0.02, glow(cyan, 30), closed=True)
    halo.location, halo.rotation_euler = (1.1, 2.12, 1.72), (math.radians(84), 0, math.radians(-9))
    area((-3.2, -1.2, 3.6), (1.1, 2.1, 1.6), 0.8, 190, purple)
    area((5.4, -1.2, 2.6), (1.1, 2.1, 1.6), 0.8, 190, cyan)
    haze((0, 14, 4), (60, 44, 12), 0.012, (0.7, 0.6, 1.0), 0.2)
    camera((-0.7, -7.2, 1.7), (-0.7, 2.1, 1.72), 36, focus=(1.1, 2.0, 1.7), fstop=0.8)
    bpy.context.scene.view_settings.look = "AgX - Punchy"
    bpy.context.scene.view_settings.exposure = 0.1


# ── paper: a landscape cut out of paper, a record for a sun ───────────────

def papercut(rnd):
    sky((1.0, 0.95, 0.88), 0.36)

    def stock(k):
        return bumped(plain(f"stock{k}", (0.86 - 0.06 * k, 0.78 - 0.076 * k, 0.61 - 0.084 * k), 0.92), 55, 0.16)
    box((0, 6.0, 3), (60, 0.1, 20), stock(0))

    def cut(y, base, waves, k, thick=0.05):
        xs = [-16 + 32 * i / 320 for i in range(321)]
        top = [base + sum(h * math.sin(x * w + p) for h, w, p in waves) for x in xs]
        n = len(xs)
        v = [(x, y, -2) for x in xs] + [(x, y, z) for x, z in zip(xs, top, strict=True)]
        ob = mesh("cut", v, [(i, i + 1, n + i + 1, n + i) for i in range(n - 1)], stock(k))
        ob.modifiers.new("t", "SOLIDIFY").thickness = thick
    # the sun: a record cut in rings, each a little nearer
    disc = plain("ink", (0.23, 0.175, 0.13), 0.9)
    sunset = (2.3, 5.3, 3.05)
    for i, r in enumerate((2.25, 2.02, 1.8, 1.58, 1.36, 1.14, 0.92)):
        m = disc if i % 2 == 0 else stock(1)
        if i % 2 == 0:
            parts = [(r - 0.085, 0.0), (r, 0.0), (r, 0.05), (r - 0.085, 0.05), (r - 0.085, 0.0)]
        else:
            parts = [(r - 0.02, 0.0), (r, 0.0), (r, 0.03), (r - 0.02, 0.03), (r - 0.02, 0.0)]
        ob = lathe(parts, m, 200, smooth=False)
        ob.location, ob.rotation_euler = (sunset[0], sunset[1] + 0.35, sunset[2]), (math.radians(90), 0, 0)
    for r, m in ((0.72, disc), (0.2, stock(0)), (0.05, disc)):
        ob = lathe([(0, 0.06), (r, 0.06), (r, 0.0)], m, 160, smooth=False)
        ob.location, ob.rotation_euler = (sunset[0], sunset[1] + 0.35 - (0.05 if r < 0.5 else 0) - (0.05 if r < 0.1 else 0), sunset[2]), (math.radians(90), 0, 0)
    for k, (y, base) in enumerate(((4.9, 2.2), (4.0, 1.72), (3.1, 1.25), (2.2, 0.85), (1.3, 0.5))):
        cut(y, base, ((0.55 - 0.06 * k, 0.42 + 0.06 * k, rnd.uniform(0, 6)), (0.2, 1.05, rnd.uniform(0, 6)), (0.05, 2.7, rnd.uniform(0, 6))), k + 1)
    # reeds in front, cut from the darkest sheet
    dark = plain("reed", (0.33, 0.25, 0.18), 0.9)
    for _ in range(34):
        x = rnd.choice((rnd.uniform(-7.2, -4.4), rnd.uniform(4.6, 7.4)))
        h, lean = rnd.uniform(1.6, 3.4), rnd.uniform(-0.5, 0.5)
        v, f = [], []
        for i in range(17):
            a = i / 16
            w = 0.035 * (1 - a) + (0.05 * math.sin((a - 0.72) / 0.28 * math.pi) if a > 0.72 else 0)
            v += [(x + lean * a * a - w, 0.5, -0.4 + h * a), (x + lean * a * a + w, 0.5, -0.4 + h * a)]
        f = [(i * 2, i * 2 + 1, i * 2 + 3, i * 2 + 2) for i in range(16)]
        mesh("reed", v, f, dark).modifiers.new("t", "SOLIDIFY").thickness = 0.03
    area((-10, -1.5, 13), (2, 4.5, 1.5), 1.5, 2600, (1.0, 0.93, 0.82))
    camera((0, -13, 2.35), (0, 4, 2.35), 48)
    bpy.context.scene.view_settings.view_transform = "Filmic"
    bpy.context.scene.view_settings.look = "None"
    bpy.context.scene.view_settings.exposure = 0.85


# ── mono: only the grooves and the light on them ──────────────────────────

def mono(rnd):
    sky((0, 0, 0), 0)
    record((1.1, 0, 0), (0, 0, 0), (0.8, 0.8, 0.8), 1.5, vinyl=vinyl_mat((0.004, 0.004, 0.004), 0.2), label2=(0.0, 0.0, 0.0))
    area((0.2, 3.4, 1.5), (1.1, 0, 0), 0.35, 95, (1, 1, 1), size_y=2.2)
    area((2.6, -3.2, 1.2), (1.1, 0, 0), 0.25, 26, (1, 1, 1), size_y=2.0)
    camera((0.1, -3.2, 1.55), (0.5, 0.1, 0.02), 37, focus=(0.9, -0.35, 0), fstop=0.35)
    bpy.context.scene.view_settings.view_transform = "Filmic"
    bpy.context.scene.view_settings.look = "Very High Contrast"
    bpy.context.scene.view_settings.exposure = 0.2


SCENES = {"midnight": midnight, "sunset_vinyl": shop, "clean_light": clean, "neon_nights": neon, "paper": papercut,
          "mono": mono}


def main():
    which, out = ARGS[0], ARGS[1]
    width = int(ARGS[2]) if len(ARGS) > 2 else 2560
    samples = int(ARGS[3]) if len(ARGS) > 3 else 220
    for name in (SCENES if which == "all" else which.split(",")):
        s = reset(width, samples)
        SCENES[name](random.Random(7))
        s.render.filepath = os.path.join(out, f"{name}.png")
        bpy.ops.render.render(write_still=True)
        print("MADE", name)


main()
