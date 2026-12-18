"""Exports a rigged character from Blender as a custom player model for the game (docs/CUSTOM_MODELS.md).

Writes an .rxcs file; put it in mods/import/custom/ and the game converts it at its next start and lists it in
"Character Model" under "Custom Models".

In Blender (4.2 or newer): open your .blend, Scripting tab, open this file, Run Script. The file is written next to
the .blend (<name>.rxcs). Options can be set in OPTIONS below.

From a shell:
    blender -b Death_model.blend --python pc/tools/blender_cvxm.py -- --out mods/import/custom/Death.rxcs --name Death
or with the bpy module from PyPI (pip install bpy):
    python3 pc/tools/blender_cvxm.py Death_model.blend --out Death.rxcs --name Death

What it does:
  * finds the armature and the meshes it deforms (an Armature modifier, or parented to one of its bones), in the rest pose;
  * maps the rig onto the game's skeleton of 20 nodes (pelvis, spine, chest, neck, head, clavicle / upper arm / forearm /
    hand per side, thigh / shin / foot per side) from the hands, feet and head (found by name) and the bones between
    them; bones the game has no node for (fingers, toes, extra spine or twist bones) give their weights to the nearest
    mapped bone above them. --bone ROLE=NAME overrides a choice (roles: pelvis spine chest neck head clav_r arm_r
    forearm_r hand_r clav_l arm_l forearm_l hand_l thigh_r shin_r foot_r thigh_l shin_l foot_l);
  * turns the model to face the game's way (its forward from the feet), scales it (default: 1 m = 10 units, the
    game's scale), stands it on the floor and poses its arms and legs as Code: Veronica's rest pose (the game plays
    its motions as turns from that pose: an A-pose's arms would hang lower in every motion);
  * keeps at most --max-verts vertices (Decimate where there are more), 4 weights per vertex;
  * takes each material's Base Color image (packed, or found next to the .blend, in its textures folders or --texdir)
    as a texture of at most --tex-size pixels; a material without one is its flat colour.
"""
import argparse
import math
import os
import re
import struct
import sys

import bpy
import mathutils

OPTIONS = {   # for Run Script in Blender (a command line overrides them)
    "name": "",          # the name in the game's lists (default: the .blend's name)
    "out": "",           # the .rxcs file (default: <blend folder>/<id>.rxcs)
    "female": False,     # moves with Claire's motions (else Chris's)
    "scale": 10.0,       # game units per metre (10: real size)
    "height": 0.0,       # or: the head's height in metres in the game (Claire's head joint is at about 1.5)
    "max_verts": 8000,
    "tex_size": 512,
    "stretch": 1.0,      # the body (not the head) this much taller
    "slim": 1.0,         # the body and the limbs' thickness this much narrower (1: as modelled)
    "head": 1.0,         # the head (and what is weighted to it: a hood, hair) scaled by this
    "arms": 1.0,         # the arms this much longer
    "texdir": "",
    "exclude": [],       # object names left out
    "bone": [],          # "role=bone" overrides
}

ROLES = ["root", "pelvis", "spine", "chest", "neck", "head", "clav_r", "arm_r", "forearm_r", "hand_r",
         "clav_l", "arm_l", "forearm_l", "hand_l", "thigh_r", "shin_r", "foot_r", "thigh_l", "shin_l", "foot_l"]
PARENT = [-1, 0, 1, 2, 3, 4, 3, 6, 7, 8, 3, 10, 11, 12, 1, 14, 15, 1, 17, 18]
R = {r: i for i, r in enumerate(ROLES)}

# Claire's rest limbs, right side, in the game's model frame before the converter's turn (the character's right at -x,
# +z forward; pc/src/import/uc.c cvx_limb)
CVX_LIMB = {"arm": (-2.35, -0.17, -0.04), "forearm": (-2.27, 0.04, 0.15), "thigh": (0.30, -4.25, -0.38), "shin": (0.08, -4.17, -0.47)}


def log(*a):
    print("[blender_cvxm]", *a)


def fail(msg):
    raise SystemExit("blender_cvxm: " + msg)


# ------------------------------------------------------------------ the rig
def find_bones(arm, x_right):
    """role -> bone name. x_right(v): how far a point is to the character's right"""
    bones = arm.data.bones
    deform = [b for b in bones if b.use_deform]
    if not deform:
        fail("the armature has no deforming bones")

    def named(pat, side=None, exclude=None):
        out = []
        for b in deform:
            low = b.name.lower()
            if re.search(pat, low) and not (exclude and re.search(exclude, low)):
                out.append(b)
        return out

    def by_side(cands):
        """the candidates split by the character's side, from their position (names can be wrong: a rig's left and right swapped)"""
        res = {}
        for s in ("r", "l"):
            c = [b for b in cands if (x_right(b.head_local) > 0) == (s == "r")]
            if c:
                # the highest in the chain: the first such bone above the others (a hand above its fingers)
                c.sort(key=lambda b: len(b.parent_recursive))
                res[s] = c[0]
        return res

    m = {}
    hands = by_side(named(r"hand|wrist|^te_|_te$", exclude=r"ik|ctrl|ctl|pole|target|finger|thumb|index|middle|ring|pinky"))
    feet = by_side(named(r"foot|feet|ankle", exclude=r"ik|ctrl|ctl|pole|target|toe|ball|heel"))
    heads = named(r"head", exclude=r"ik|ctrl|ctl|end|top|nub")
    for s in ("r", "l"):
        if s not in hands:
            fail("no %s hand bone found (name it ...Hand..., or use --bone hand_%s=NAME)" % ("right" if s == "r" else "left", s))
        if s not in feet:
            fail("no %s foot bone found (name it ...Foot..., or use --bone foot_%s=NAME)" % ("right" if s == "r" else "left", s))
        m["hand_" + s] = hands[s]
        m["foot_" + s] = feet[s]
    if not heads:
        fail("no head bone found (use --bone head=NAME)")
    heads.sort(key=lambda b: len(b.parent_recursive))
    m["head"] = heads[0]
    return m


def complete(arm, m, over):
    """the rest of the roles from the hands, the feet and the head: the bones between them"""
    bones = arm.data.bones
    for k, v in over.items():
        if k not in R or k == "root":
            fail("unknown role %s (roles: %s)" % (k, " ".join(ROLES[1:])))
        if v not in bones:
            fail("no bone %s" % v)
        m[k] = bones[v]

    def up(b):
        p = b.parent
        while p is not None and not p.use_deform:
            p = p.parent
        return p

    for s in ("r", "l"):
        if "forearm_" + s not in m:
            m["forearm_" + s] = up(m["hand_" + s])
        if "arm_" + s not in m:
            m["arm_" + s] = up(m["forearm_" + s])
        if "shin_" + s not in m:
            m["shin_" + s] = up(m["foot_" + s])
        if "thigh_" + s not in m:
            m["thigh_" + s] = up(m["shin_" + s])
    for k in ("forearm_r", "arm_r", "forearm_l", "arm_l", "shin_r", "thigh_r", "shin_l", "thigh_l"):
        if m[k] is None:
            fail("the chain above %s ends too early (use --bone %s=NAME)" % (k.split("_")[0], k))
    if "neck" not in m:
        m["neck"] = up(m["head"])
    chain_head = [m["head"]] + list(m["head"].parent_recursive)

    def ancestors(b):
        return [b] + list(b.parent_recursive)

    if "pelvis" not in m:   # where the legs meet
        a = ancestors(up(m["thigh_r"]) or m["thigh_r"])
        bl = set(x.name for x in ancestors(m["thigh_l"]))
        common = [x for x in a if x.name in bl and x.use_deform]
        if not common:
            fail("the legs do not hang from one bone (use --bone pelvis=NAME)")
        m["pelvis"] = common[0]
    for s in ("r", "l"):   # the clavicle: the bone above the upper arm, unless that is on the spine
        if "clav_" + s not in m:
            c = up(m["arm_" + s])
            m["clav_" + s] = None if c is None or c in chain_head else c
    if "chest" not in m:   # where the arms meet the spine
        cands = [up(m["clav_" + s]) if m["clav_" + s] is not None else up(m["arm_" + s]) for s in ("r", "l")]
        on_spine = [c for c in cands if c is not None and c in chain_head]
        if not on_spine:
            fail("the arms do not hang from the spine above the neck's bones (use --bone chest=NAME)")
        on_spine.sort(key=lambda b: len(b.parent_recursive))
        m["chest"] = on_spine[-1]
    if m["neck"] is not None and (m["neck"] == m["chest"] or m["neck"] not in chain_head or
                                  m["chest"] not in list(m["neck"].parent_recursive)):
        m["neck"] = None
    if "spine" not in m:   # the lowest bone between the pelvis and the chest
        between = []
        b = up(m["chest"])
        while b is not None and b != m["pelvis"]:
            between.append(b)
            b = up(b)
        if b is None:
            fail("the chest does not hang from the pelvis (use --bone pelvis=NAME / chest=NAME)")
        m["spine"] = between[-1] if between else None
    for k in ROLES[1:]:
        log("%-10s %s" % (k, m[k].name if m.get(k) is not None else "(made: no bone of its own)"))
    return m


# ------------------------------------------------------------------ textures
def lin2srgb(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def base_image(mat):
    """the material's Base Color image (followed back through the nodes in between), else its flat colour"""
    if not mat or not mat.use_nodes or not mat.node_tree:
        col = mat.diffuse_color if mat else (0.8, 0.8, 0.8, 1)
        return None, tuple(col[:3])
    nt = mat.node_tree
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) or \
        next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    shader = None
    if out and out.inputs["Surface"].is_linked:
        shader = out.inputs["Surface"].links[0].from_node
    shader = shader or next((n for n in nt.nodes if n.type in ("BSDF_PRINCIPLED", "BSDF_DIFFUSE", "EMISSION")), None)
    if shader is None:
        return None, (0.8, 0.8, 0.8)
    sock = shader.inputs.get("Base Color") or shader.inputs.get("Color")
    if sock is None:
        return None, (0.8, 0.8, 0.8)
    seen = 0
    node = sock.links[0].from_node if sock.is_linked else None
    while node is not None and seen < 16:
        seen += 1
        if node.type == "TEX_IMAGE" and node.image:
            return node.image, tuple(sock.default_value[:3])
        nxt = None
        for i in node.inputs:
            if i.is_linked and i.type in ("RGBA", "VECTOR", "VALUE") and i.name not in ("Vector", "Fac"):
                nxt = i.links[0].from_node
                break
        node = nxt
    col = tuple(sock.default_value[:3])
    if shader.type == "BSDF_PRINCIPLED":   # a glowing material (the eyes) shows its emission colour
        e, s = shader.inputs.get("Emission Color"), shader.inputs.get("Emission Strength")
        if e is not None and s is not None and s.default_value > 0 and max(e.default_value[:3]) > 0.05 and not e.is_linked:
            col = tuple(min(1.0, 0.5 * a + 0.5 * b) for a, b in zip(col, e.default_value[:3]))
    return None, col


def load_pixels(img, texdirs):
    """RGBA bytes, w, h of an image (packed or found on disk); None if not found"""
    if img.has_data or img.packed_file:
        try:
            if img.size[0] and img.size[1]:
                return img
        except Exception:
            pass
    names = [bpy.path.basename(img.filepath or img.name), img.name]
    for d in texdirs:
        for n in names:
            p = os.path.join(d, n)
            if n and os.path.isfile(p):
                try:
                    im = bpy.data.images.load(p, check_existing=False)
                    if im.size[0]:
                        log("texture %s found at %s" % (img.name, p))
                        return im
                except Exception:
                    pass
    try:   # its own path
        p = bpy.path.abspath(img.filepath)
        if p and os.path.isfile(p):
            img.reload()
            if img.size[0]:
                return img
    except Exception:
        pass
    return None


def pow2(n, cap):
    p = 8
    while p < n and p < cap:
        p *= 2
    return p


def image_rgba(img, cap):
    im = img.copy()
    w, h = pow2(im.size[0], cap), pow2(im.size[1], cap)
    if (w, h) != tuple(im.size):
        im.scale(w, h)
    px = list(im.pixels[:])
    alpha = im.alpha_mode != "NONE" and im.channels == 4
    out = bytearray(w * h * 4)
    for y in range(h):   # Blender's rows go up; the game's (and the UVs written, v down) go down
        src = (h - 1 - y) * w * 4
        dst = y * w * 4
        for i in range(w * 4):
            v = px[src + i]
            if i % 4 == 3 and not alpha:
                v = 1.0
            out[dst + i] = max(0, min(255, int(v * 255 + 0.5)))
    bpy.data.images.remove(im)
    return w, h, bytes(out)


def flat_rgba(col):
    c = bytes([max(0, min(255, int(lin2srgb(max(0.0, v)) * 255 + 0.5))) for v in col[:3]] + [255])
    return 8, 8, c * 64


# ------------------------------------------------------------------ export
def export(opt):
    scn = bpy.context.scene
    arms = [o for o in scn.objects if o.type == "ARMATURE"]
    if not arms:
        fail("no armature in the scene")

    def users(a):
        return [o for o in scn.objects if o.type == "MESH" and (any(md.type == "ARMATURE" and md.object == a for md in o.modifiers) or
                                                              (o.parent == a and o.parent_type == "BONE"))]
    arm = max(arms, key=lambda a: len(users(a)))
    meshes = [o for o in users(arm) if o.name not in opt["exclude"] and not o.hide_render and len(o.data.polygons)]
    if not meshes:
        fail("no meshes deformed by the armature %s" % arm.name)
    skipped = [o.name for o in scn.objects if o.type == "MESH" and o not in meshes and len(o.data.polygons) and not o.hide_render and
               not o.name.startswith("WGT")]
    log("armature %s; meshes: %s" % (arm.name, ", ".join(o.name for o in meshes)))
    if skipped:
        log("left out (not on the armature): %s" % ", ".join(skipped))

    old_pose = arm.data.pose_position
    arm.data.pose_position = "REST"
    bpy.context.view_layer.update()
    try:
        return export_rest(opt, arm, meshes)
    finally:
        arm.data.pose_position = old_pose
        bpy.context.view_layer.update()


def export_rest(opt, arm, meshes):
    AW = arm.matrix_world
    bones = arm.data.bones

    def wpos(b, tail=False):
        return AW @ (b.tail_local if tail else b.head_local)

    # the character's frame: up is the scene's z, forward from the feet (heel to toe), right = forward x up
    up = mathutils.Vector((0, 0, 1))
    feet = [b for b in bones if b.use_deform and re.search(r"foot|feet|ankle", b.name, re.I) and not re.search(r"ik|ctrl|toe|heel", b.name, re.I)]
    fwd = mathutils.Vector((0, 0, 0))
    for b in feet:
        d = wpos(b, True) - wpos(b)
        d.z = 0
        if d.length > 1e-6:
            fwd += d.normalized()
    if fwd.length < 1e-3:
        fwd = mathutils.Vector((0, -1, 0))   # (Blender's front view)
        log("no feet pointing forward: facing -y assumed")
    fwd.normalize()
    right = fwd.cross(up).normalized()

    def x_right(v):   # armature space point: how far to the character's right
        return (AW @ v).dot(right)

    m = find_bones(arm, x_right)
    over = dict(s.split("=", 1) for s in opt["bone"])
    m = complete(arm, m, over)

    # deform bone -> role: its own, else the nearest mapped bone above it, else the pelvis
    role_of_bone = {}
    for k, b in m.items():
        if b is not None:
            role_of_bone[b.name] = R[k]
    bone_role = {}
    for b in bones:
        p = b
        while p is not None and p.name not in role_of_bone:
            p = p.parent
        bone_role[b.name] = role_of_bone[p.name] if p is not None else R["pelvis"]

    # rest positions (world)
    rest = [None] * len(ROLES)
    rest[R["root"]] = AW @ mathutils.Vector((0, 0, 0))   # (replaced below: the floor under the pelvis)
    for k, b in m.items():
        if b is not None:
            rest[R[k]] = wpos(b)
    if rest[R["spine"]] is None:
        rest[R["spine"]] = rest[R["pelvis"]].lerp(rest[R["chest"]], 0.5)
    if rest[R["neck"]] is None:
        rest[R["neck"]] = rest[R["chest"]].lerp(rest[R["head"]], 0.7)
    for s in ("r", "l"):
        if rest[R["clav_" + s]] is None:
            rest[R["clav_" + s]] = rest[R["chest"]].lerp(rest[R["arm_" + s]], 0.5)

    # the meshes in the rest pose (decimated to the budget)
    dg = bpy.context.evaluated_depsgraph_get()
    counts = {}
    for o in meshes:
        e = o.evaluated_get(dg)
        me = e.to_mesh()
        counts[o.name] = len(me.vertices)
        e.to_mesh_clear()
    total = sum(counts.values())
    added = []
    est = total * 1.15   # (UV seams and hard edges split some)
    if est > opt["max_verts"]:
        ratio = max(0.05, opt["max_verts"] / est * 0.95)
        big = sorted(meshes, key=lambda o: -counts[o.name])
        for o in big:   # the large meshes first: a small one (eyes, hands) keeps its shape
            if counts[o.name] < total * 0.08:
                continue
            md = o.modifiers.new("cvxm_decimate", "DECIMATE")
            md.ratio = ratio
            o.modifiers.move(o.modifiers.find(md.name), 0)   # (before the Armature modifier: its weights are kept)
            added.append((o, md))
        log("%d vertices: decimated to about %.0f%% (--max-verts %d)" % (total, ratio * 100, opt["max_verts"]))
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()

    try:
        verts, tris, texs = gather(opt, arm, meshes, dg, bone_role, m)
    finally:
        for o, md in added:
            o.modifiers.remove(md)

    if len(verts) > 12288:
        fail("%d vertices: more than the game's 12288; lower --max-verts" % len(verts))

    # into the game's frame: x = the character's left, y up, z forward; units; the floor at y 0
    floor = min(v[0].dot(up) for v in verts)
    o = rest[R["pelvis"]].copy()
    o = o - up * (o.dot(up) - floor)
    head_h = (rest[R["head"]] - o).dot(up)
    scale = opt["scale"] if opt["height"] <= 0 else opt["height"] * 10.0 / head_h
    log("head joint at %.2f m; scale %.2f units per Blender unit" % (head_h, scale))

    def to_game(p, point=True):
        d = p - o if point else p
        return mathutils.Vector((-d.dot(right) * scale if point else -d.dot(right), d.dot(up) * (scale if point else 1),
                                 d.dot(fwd) * (scale if point else 1)))

    rg = [to_game(p) for p in rest]
    rg[R["root"]] = mathutils.Vector((0, 0, 0))
    for s, sign in (("r", -1), ("l", 1)):   # the clavicles 0.2 out from the chest at least (the game's rig takes an arm from 0.15)
        c = R["clav_" + s]
        if abs(rg[c].x - rg[R["chest"]].x) < 0.2:
            rg[c].x = rg[R["chest"]].x + 0.2 * sign
    hips = max(rg[R["thigh_r"]].y, rg[R["thigh_l"]].y)
    if rg[R["pelvis"]].y < hips + 0.6:   # (the game's rig takes a leg only from 0.5 below the pelvis node: else no animation)
        rg[R["pelvis"]].y = hips + 0.6
    gv = [(to_game(p), to_game(n, False).normalized(), uv, js) for p, n, uv, js in verts]
    gv, rg = repose(gv, rg)
    if opt["stretch"] != 1 or opt["slim"] != 1 or opt["head"] != 1 or opt["arms"] != 1:
        gv, rg = reshape(gv, rg, opt["stretch"], opt["slim"], opt["head"], opt["arms"])
        log("reshaped: body %.2fx taller, %.2fx as wide, head %.2fx, arms %.2fx long; head joint now at %.2f m" %
            (opt["stretch"], opt["slim"], opt["head"], opt["arms"], rg[R["head"]].y / 10.0))

    tex_data = []
    for t in texs:
        tex_data.append(t)
    female = 1 if opt["female"] else 0
    write(opt["out"], opt["name"], female, rg, gv, tris, tex_data)
    log("wrote %s: %d vertices, %d triangles, %d textures" % (opt["out"], len(gv), len(tris), len(tex_data)))


def gather(opt, arm, meshes, dg, bone_role, m):
    blend_dir = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else os.getcwd()
    texdirs = [d for d in (opt["texdir"], blend_dir, os.path.join(blend_dir, "Textures"), os.path.join(blend_dir, "textures"),
                           os.path.join(blend_dir, "..", "Textures"), os.path.join(blend_dir, "..", "textures")) if d]
    verts, tris, texs = [], [], []
    tex_of = {}   # material name -> texture slot
    flat = set()
    for o in meshes:
        e = o.evaluated_get(dg)
        me = e.to_mesh()
        me.calc_loop_triangles()
        W = e.matrix_world
        N = W.to_3x3().inverted_safe().transposed()
        rigid = bone_role.get(o.parent_bone) if o.parent_type == "BONE" else None
        has_arm = any(md.type == "ARMATURE" for md in o.modifiers)
        groups = {g.index: g.name for g in e.vertex_groups}
        uvl = me.uv_layers.active.data if me.uv_layers.active else None
        cn = me.corner_normals
        slots = []
        for i, ms in enumerate(me.materials or [None]):
            key = ms.name if ms else "<none>"
            if key not in tex_of:
                img, col = base_image(ms)
                data = None
                if img is not None:
                    found = load_pixels(img, texdirs)
                    if found is not None:
                        data = image_rgba(found, opt["tex_size"])
                    else:
                        log("WARNING: texture %s of %s not found (pack it, or put it next to the .blend, or --texdir): a flat colour" %
                            (bpy.path.basename(img.filepath or img.name), key))
                if data is None:
                    data = flat_rgba(col)
                    flat.add(key)
                if len(texs) >= 16:
                    fail("more than 16 materials")
                tex_of[key] = len(texs)
                texs.append(data)
            slots.append(tex_of[key])
        weights = []
        for v in me.vertices:
            acc = {}
            if rigid is not None:
                acc[rigid] = 1.0
            elif has_arm:
                for g in v.groups:
                    bn = groups.get(g.group)
                    if bn is None or g.weight <= 0 or bn not in bone_role or not arm.data.bones[bn].use_deform:
                        continue
                    r = bone_role[bn]
                    acc[r] = acc.get(r, 0.0) + g.weight
            if not acc:
                acc[R["pelvis"]] = 1.0
            top = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
            s = sum(w for _, w in top)
            weights.append([(r, w / s) for r, w in top])
        index = {}
        for lt in me.loop_triangles:
            mi = lt.material_index if lt.material_index < len(slots) else 0
            tex = slots[mi]
            mat_key = (me.materials[mi].name if me.materials and me.materials[mi] else "<none>")
            tri = []
            for li, vi in zip(lt.loops, lt.vertices):
                if uvl is not None and mat_key not in flat:
                    u, v = uvl[li].uv
                else:
                    u, v = 0.5, 0.5
                n = cn[li].vector
                key = (vi, round(u, 5), round(v, 5), round(n.x, 3), round(n.y, 3), round(n.z, 3), tex)
                k = index.get(key)
                if k is None:
                    k = len(verts)
                    index[key] = k
                    p = W @ me.vertices[vi].co
                    verts.append((p, (N @ n).normalized(), (u, 1.0 - v), weights[vi]))
                tri.append(k)
            if tri[0] != tri[1] and tri[1] != tri[2] and tri[0] != tri[2]:
                tris.append((tri[0], tri[1], tri[2], tex))
        e.to_mesh_clear()
    return verts, tris, texs


def rot_from_to(u, v):
    if u.length < 1e-6 or v.length < 1e-6:
        return mathutils.Matrix.Identity(3)
    return u.normalized().rotation_difference(v.normalized()).to_matrix()


def repose(gv, rg):
    """the limbs turned onto Code: Veronica's rest directions (uc.c repose), the mesh with them by its weights"""
    Rm = [mathutils.Matrix.Identity(3) for _ in ROLES]
    to = [p.copy() for p in rg]
    for a, b, c, limb in (("arm_r", "forearm_r", "hand_r", "arm"), ("arm_l", "forearm_l", "hand_l", "arm"),
                          ("thigh_r", "shin_r", "foot_r", "thigh"), ("thigh_l", "shin_l", "foot_l", "thigh")):
        left = a.endswith("_l")
        second = "forearm" if limb == "arm" else "shin"
        d1 = mathutils.Vector(CVX_LIMB[limb])
        d2 = mathutils.Vector(CVX_LIMB[second])
        if left:
            d1.x, d2.x = -d1.x, -d2.x
        ia, ib, ic = R[a], R[b], R[c]
        u1, u2 = rg[ib] - rg[ia], rg[ic] - rg[ib]
        Rm[ia] = rot_from_to(u1, d1)
        to[ib] = to[ia] + Rm[ia] @ u1
        w = Rm[ia] @ u2
        Rm[ib] = rot_from_to(w, d2) @ Rm[ia]
        to[ic] = to[ib] + Rm[ib] @ u2
        if limb == "arm":
            Rm[ic] = Rm[ib]   # (the hand along the forearm; a foot keeps its turn: flat on the floor)
        # the bones below the moved ones (none on the 20-node skeleton) would follow here
    out = []
    for p, n, uv, js in gv:
        np_, nn = mathutils.Vector((0, 0, 0)), mathutils.Vector((0, 0, 0))
        for r, wt in js:
            np_ += wt * (Rm[r] @ (p - rg[r]) + to[r])
            nn += wt * (Rm[r] @ n)
        out.append((np_, nn.normalized() if nn.length > 1e-9 else mathutils.Vector((0, 1, 0)), uv, js))
    return out, to


def reshape(gv, rg, stretch, slim, head, arms):
    """proportions changed in the game's rest pose (arms level along x, y up): per node an affine map, the mesh by its
    weights (smooth across joints). Body nodes: x and z by `slim` about the body's axis, y by `stretch` from the floor.
    Arms: from the clavicle on along x by `arms`, their thickness (y, z about the arm) by `slim`. Head: uniform by `head`
    about the head joint (the neck's top), which moves with the body."""
    body = mathutils.Matrix(((slim, 0, 0), (0, stretch, 0), (0, 0, slim)))
    arm = mathutils.Matrix(((arms, 0, 0), (0, slim, 0), (0, 0, slim)))
    hd = mathutils.Matrix.Diagonal((head, head, head))
    lin = [body] * len(ROLES)   # per node: p -> lin @ (p - piv) + to
    piv = [mathutils.Vector((0, 0, 0))] * len(ROLES)
    to = [mathutils.Vector((0, 0, 0))] * len(ROLES)
    nr = [body @ p for p in rg]
    for s in ("r", "l"):
        c = R["clav_" + s]
        for k in ("clav_", "arm_", "forearm_", "hand_"):
            i = R[k + s]
            lin[i], piv[i], to[i] = arm, rg[c], body @ rg[c]
            nr[i] = arm @ (rg[i] - rg[c]) + body @ rg[c]
    i = R["head"]
    lin[i], piv[i], to[i] = hd, rg[i], body @ rg[i]
    out = []
    for p, n, uv, js in gv:
        q, m = mathutils.Vector((0, 0, 0)), mathutils.Vector((0, 0, 0))
        for r, wt in js:
            q += wt * (lin[r] @ (p - piv[r]) + to[r])
            m += wt * (lin[r].inverted().transposed() @ n)
        out.append((q, m.normalized() if m.length > 1e-9 else n, uv, js))
    return out, nr


def write(path, name, female, rg, gv, tris, texs):
    b = bytearray()
    b += struct.pack("<4sIIIIIII", b"RXCS", 1, len(ROLES), len(gv), len(tris), len(texs), female, 0)
    nm = name.encode("utf-8")[:47]
    b += nm + bytes(48 - len(nm))
    for i, p in enumerate(rg):
        par = PARENT[i]
        d = p - (rg[par] if par >= 0 else mathutils.Vector((0, 0, 0)))
        b += struct.pack("<i3f", par, d.x, d.y, d.z)
    for p, n, uv, js in gv:
        jj = list(js) + [(0, 0.0)] * (4 - len(js))
        b += struct.pack("<8f4B4f", p.x, p.y, p.z, n.x, n.y, n.z, uv[0], uv[1], *[j for j, _ in jj], *[w for _, w in jj])
    for t in tris:
        b += struct.pack("<3Ii", *t)
    for w, h, px in texs:
        b += struct.pack("<II", w, h) + px
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b)


def main():
    argv = sys.argv
    args = argv[argv.index("--") + 1:] if "--" in argv else (argv[1:] if not bpy.app.binary_path or "blender" not in os.path.basename(bpy.app.binary_path).lower() else [])
    ap = argparse.ArgumentParser(description="Blender character -> the game's custom model (.rxcs)")
    ap.add_argument("blend", nargs="?", help="the .blend (with the bpy module; inside Blender: the open file)")
    ap.add_argument("--out")
    ap.add_argument("--name")
    ap.add_argument("--female", action="store_true")
    ap.add_argument("--scale", type=float)
    ap.add_argument("--height", type=float)
    ap.add_argument("--max-verts", type=int, dest="max_verts")
    ap.add_argument("--tex-size", type=int, dest="tex_size")
    ap.add_argument("--texdir")
    ap.add_argument("--exclude", action="append")
    ap.add_argument("--bone", action="append", help="ROLE=BONE")
    ap.add_argument("--stretch", type=float, help="the body this much taller (the head kept)")
    ap.add_argument("--slim", type=float, help="the body and limbs this much narrower")
    ap.add_argument("--head", type=float, help="the head scaled by this")
    ap.add_argument("--arms", type=float, help="the arms this much longer")
    a = ap.parse_args(args)
    opt = dict(OPTIONS)
    for k, v in vars(a).items():
        if v is not None and k != "blend" and v is not False:
            opt[k] = v
    if a.blend:
        bpy.ops.wm.open_mainfile(filepath=os.path.abspath(a.blend))
    if not bpy.data.filepath and not opt["out"]:
        fail("save the .blend first, or give --out")
    stem = os.path.splitext(os.path.basename(bpy.data.filepath))[0] if bpy.data.filepath else "custom"
    ident = re.sub(r"[^A-Za-z0-9_]", "_", stem)
    if not opt["name"]:
        opt["name"] = stem.replace("_", " ")
    if not opt["out"]:
        opt["out"] = os.path.join(os.path.dirname(bpy.data.filepath), ident + ".rxcs")
    base = os.path.splitext(os.path.basename(opt["out"]))[0]
    if not re.fullmatch(r"[A-Za-z0-9_]+", base):
        fail("the file name %s may only have letters, digits and _ (the game skips others)" % base)
    opt["tex_size"] = max(8, min(1024, int(opt["tex_size"])))
    export(opt)


if __name__ == "__main__":
    main()
