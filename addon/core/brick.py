"""Brick Generator — ported from Red Panda ``Addon_Brick_Generator`` + ``RP_Bricks``.

The bricks themselves come from the ``Bricks_Node`` Geometry Nodes group shipped
in ``resources/Brick_Node_FDST.blend`` (copied unchanged from Red Panda, with its
``Brick_Ruin`` material). This module only creates the driver geometry, wires
the modifier and bakes the result.

Changes from Red Panda:
* GN inputs are set **by name** through ``geonodes.set_modifier_socket`` (Blender
  5.2 ``mod.properties.inputs``) — Red Panda poked ``Socket_15`` directly.
* No ``bpy.ops`` selection juggling to add the modifier; collections are made
  with plain data API calls.
* Missing ``Brick_Ruin`` textures are relinked with the shared Find Texture
  index (``core.cleanup``) instead of a second background ``os.walk`` thread.
* ``Apply LODs`` evaluates through the depsgraph (``new_from_object``) and joins
  with bmesh, so it does not duplicate/convert/join through operators.
"""

from __future__ import annotations

import heapq
import math
import os
from collections import deque

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import geonodes

BLEND_NAME = "Brick_Node_FDST.blend"
NODE_GROUP = "Bricks_Node"
MATERIAL = "Brick_Ruin"
LOD_SOCKET = "LODs"

COL_CUTTER = "RP_GN_Cutter"
COL_BRICKS = "RP_Bricks"
COL_APPLY = "RP_Apply_brick"
BRICK_TAG = "fdt_brick"


def blend_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", BLEND_NAME)


def is_brick_group(ng) -> bool:
    return ng is not None and (ng.name == NODE_GROUP or ng.name.startswith(NODE_GROUP + "."))


# ---------------------------------------------------------------------------
# Asset
# ---------------------------------------------------------------------------


def append_node_group(*, fresh: bool = False) -> bpy.types.NodeTree:
    """Return ``Bricks_Node`` (append from the bundled blend if missing or ``fresh``)."""
    if not fresh:
        ng = bpy.data.node_groups.get(NODE_GROUP)
        if ng is not None:
            return ng
    path = blend_path()
    if not os.path.isfile(path):
        raise FileNotFoundError(f"{BLEND_NAME} not found in resources")
    before = {ng.name for ng in bpy.data.node_groups}
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        if NODE_GROUP not in src.node_groups:
            raise RuntimeError(f"{BLEND_NAME} has no node group {NODE_GROUP}")
        dst.node_groups = [NODE_GROUP]
    new = [ng for ng in bpy.data.node_groups if ng.name not in before and is_brick_group(ng)]
    return new[-1] if new else bpy.data.node_groups[NODE_GROUP]


def _material_in_tree(tree, seen=None):
    seen = seen if seen is not None else set()
    if tree is None or tree.name in seen:
        return None
    seen.add(tree.name)
    for node in tree.nodes:
        mat = getattr(node, "material", None)
        if mat is not None:
            return mat
        for sock in getattr(node, "inputs", []):
            if getattr(sock, "type", "") == "MATERIAL" and getattr(sock, "default_value", None) is not None:
                return sock.default_value
        found = _material_in_tree(getattr(node, "node_tree", None), seen)
        if found is not None:
            return found
    return None


def brick_material(ng=None):
    return bpy.data.materials.get(MATERIAL) or _material_in_tree(ng or bpy.data.node_groups.get(NODE_GROUP))


def relink_material_textures(mat, svn_root: str):
    """Relink missing ``Brick_Ruin`` textures through the shared Find Texture index."""
    from . import cleanup

    if mat is None or not svn_root or not os.path.isdir(svn_root):
        return None
    return cleanup.relink_missing_textures([mat], svn_root)


# ---------------------------------------------------------------------------
# Collections / modifier
# ---------------------------------------------------------------------------


def ensure_collection(scene, name: str) -> bpy.types.Collection:
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
    if col not in scene.collection.children_recursive:
        scene.collection.children.link(col)
    return col


def move_to_collection(obj, col) -> None:
    if col.objects.get(obj.name) is None:
        col.objects.link(obj)
    for other in list(obj.users_collection):
        if other != col:
            other.objects.unlink(obj)


def brick_modifier(obj):
    for mod in getattr(obj, "modifiers", []):
        if mod.type == "NODES" and (mod.name == NODE_GROUP or is_brick_group(mod.node_group)):
            return mod
    return None


def add_brick_modifier(obj, ng=None, lod: int | None = None):
    """Add (or reuse) the Bricks_Node modifier and the Brick_Ruin material."""
    ng = ng or append_node_group()
    mod = brick_modifier(obj)
    if mod is None:
        mod = obj.modifiers.new(name=NODE_GROUP, type="NODES")
    mod.node_group = ng
    if lod is not None:
        geonodes.set_modifier_socket(mod, LOD_SOCKET, int(lod))
    mat = brick_material(ng)
    data = getattr(obj, "data", None)
    if mat is not None and data is not None and hasattr(data, "materials") and mat.name not in [m.name for m in data.materials if m]:
        data.materials.append(mat)
    obj[BRICK_TAG] = True
    return mod


def brick_objects(scene=None) -> list[bpy.types.Object]:
    objs = []
    for name in (COL_CUTTER, COL_BRICKS):
        col = bpy.data.collections.get(name)
        if col is not None:
            objs.extend(o for o in col.all_objects if brick_modifier(o) is not None)
    return list(dict.fromkeys(objs))


def set_lods(value: int, scene=None) -> int:
    count = 0
    for obj in brick_objects(scene):
        geonodes.set_modifier_socket(brick_modifier(obj), LOD_SOCKET, int(value))
        obj.update_tag()
        count += 1
    return count


def repair_nodes() -> tuple[bpy.types.NodeTree, int]:
    """Append a fresh Bricks_Node and point every brick modifier at it."""
    fresh = append_node_group(fresh=True)
    replaced = 0
    for obj in bpy.data.objects:
        for mod in getattr(obj, "modifiers", []):
            if mod.type == "NODES" and (mod.name == NODE_GROUP or is_brick_group(mod.node_group)):
                mod.node_group = fresh
                replaced += 1
    return fresh, replaced


# ---------------------------------------------------------------------------
# Drivers (the geometry Bricks_Node grows bricks along)
# ---------------------------------------------------------------------------


def create_edge_brick(context, length: float = 3.0, lod: int = 0) -> bpy.types.Object:
    """``RP_Brick_Cut``: a 2-vertex line along +Y at the 3D cursor."""
    mesh = bpy.data.meshes.new("RP_Brick_Cut")
    half = length * 0.5
    mesh.from_pydata([(0.0, -half, 0.0), (0.0, half, 0.0)], [(0, 1)], [])
    obj = bpy.data.objects.new("RP_Brick_Cut", mesh)
    obj.location = context.scene.cursor.location
    move_to_collection_new(context, obj, COL_CUTTER)
    add_brick_modifier(obj, lod=lod)
    return obj


def create_empty_path(context, lod: int = 0) -> bpy.types.Object:
    mesh = bpy.data.meshes.new("RP_Brick_Cut")
    obj = bpy.data.objects.new("RP_Brick_Cut", mesh)
    move_to_collection_new(context, obj, COL_CUTTER)
    add_brick_modifier(obj, lod=lod)
    return obj


def move_to_collection_new(context, obj, col_name: str) -> None:
    col = ensure_collection(context.scene, col_name)
    col.objects.link(obj)


def append_path_point(obj, world_co: Vector) -> None:
    """Add a vertex at ``world_co`` and connect it to the previous last vertex."""
    mesh = obj.data
    local = obj.matrix_world.inverted() @ world_co
    n = len(mesh.vertices)
    mesh.vertices.add(1)
    mesh.vertices[n].co = local
    if n > 0:
        e = len(mesh.edges)
        mesh.edges.add(1)
        mesh.edges[e].vertices = (n - 1, n)
    mesh.update()


def _face_basis(face, mw: Matrix):
    m3 = mw.to_3x3()
    n = (m3 @ face.normal).normalized()
    u = None
    for lp in face.loops:
        e = m3 @ (lp.link_loop_next.vert.co - lp.vert.co)
        e = e - n * e.dot(n)
        if e.length > 1e-9:
            u = e.normalized()
            break
    if u is None:
        t = Vector((1.0, 0.0, 0.0)) if abs(n.x) < 0.9 else Vector((0.0, 1.0, 0.0))
        u = (t - n * t.dot(n)).normalized()
    v = n.cross(u).normalized()
    return mw @ face.calc_center_median(), u, v, n


def face_midline_segments(obj, faces, axis_mode: str = "LONGEST", length_scale: float = 1.0,
                          normal_offset: float = 0.0) -> list[tuple[Vector, Vector]]:
    """One world-space midline per face (U / V / LONGEST / SHORTEST axis)."""
    mw = obj.matrix_world
    segs = []
    for face in faces:
        if len(face.verts) < 3:
            continue
        c, u, v, n = _face_basis(face, mw)
        us = [(mw @ vv.co - c).dot(u) for vv in face.verts]
        vs = [(mw @ vv.co - c).dot(v) for vv in face.verts]
        su, sv = max(us) - min(us), max(vs) - min(vs)
        if axis_mode == "U":
            use_u = True
        elif axis_mode == "V":
            use_u = False
        elif axis_mode == "SHORTEST":
            use_u = su < sv
        else:
            use_u = su >= sv
        axis, size = (u, su) if use_u else (v, sv)
        half = 0.5 * size * length_scale
        base = c + n * normal_offset
        segs.append((base - axis * half, base + axis * half))
    return segs


def create_from_segments(context, segments, name: str = "RP_Brick", lod: int = 0) -> bpy.types.Object:
    verts, edges = [], []
    for p0, p1 in segments:
        i = len(verts)
        verts.extend([p0, p1])
        edges.append((i, i + 1))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, edges, [])
    obj = bpy.data.objects.new(name, mesh)
    move_to_collection_new(context, obj, COL_CUTTER)
    add_brick_modifier(obj, lod=lod)
    return obj


def add_to_objects(context, objects, lod: int = 0) -> int:
    """Move meshes into RP_GN_Cutter and give them the Bricks_Node modifier."""
    ng = append_node_group()
    col = ensure_collection(context.scene, COL_CUTTER)
    n = 0
    for obj in objects:
        if obj.type not in {"MESH", "CURVE"}:
            continue
        move_to_collection(obj, col)
        add_brick_modifier(obj, ng, lod=lod)
        n += 1
    return n


# ---------------------------------------------------------------------------
# Apply LODs (bake)
# ---------------------------------------------------------------------------


def apply_lods(context, lod: int) -> bpy.types.Object | None:
    """Bake every brick object to one mesh ``Apply_Brick_LOD#`` in RP_Apply_brick."""
    objs = brick_objects(context.scene)
    if not objs:
        return None
    set_lods(lod)
    depsgraph = context.evaluated_depsgraph_get()
    depsgraph.update()
    bm = bmesh.new()
    mats: list = []
    for obj in objs:
        ev = obj.evaluated_get(depsgraph)
        try:
            me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=depsgraph)
        except RuntimeError:
            continue
        me.transform(obj.matrix_world)
        remap = []
        for m in me.materials:
            if m not in mats:
                mats.append(m)
            remap.append(mats.index(m))
        if remap:
            idx = [0] * len(me.polygons)
            me.polygons.foreach_get("material_index", idx)
            me.polygons.foreach_set("material_index", [remap[i] if i < len(remap) else 0 for i in idx])
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
    if not bm.faces and not bm.edges:
        bm.free()
        return None
    name = f"Apply_Brick_LOD{int(lod)}"
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for m in mats:
        mesh.materials.append(m)
    out = bpy.data.objects.new(name, mesh)
    ensure_collection(context.scene, COL_APPLY).objects.link(out)
    return out


# ---------------------------------------------------------------------------
# Box Tube Cover (RP_Bricks)
# ---------------------------------------------------------------------------


def _adjacency(bm):
    return {v.index: [(e.other_vert(v).index, e.calc_length()) for e in v.link_edges] for v in bm.verts}


def _islands(bm):
    seen, out = set(), []
    for v in bm.verts:
        if v.index in seen:
            continue
        isl, q = set(), deque([v.index])
        seen.add(v.index)
        while q:
            cur = q.popleft()
            isl.add(cur)
            for e in bm.verts[cur].link_edges:
                o = e.other_vert(bm.verts[cur]).index
                if o not in seen:
                    seen.add(o)
                    q.append(o)
        out.append(isl)
    return out


def _dijkstra(sources, island, adj):
    dist = {s: 0.0 for s in sources}
    parent = {s: None for s in sources}
    pq = [(0.0, s) for s in sources]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]:
            continue
        for v, w in adj[u]:
            if v in island and (v not in dist or d + w < dist[v]):
                dist[v] = d + w
                parent[v] = u
                heapq.heappush(pq, (d + w, v))
    return dist, parent


def _centerline(island, adj):
    da, _ = _dijkstra([next(iter(island))], island, adj)
    a = max(da, key=da.get)
    db, pb = _dijkstra([a], island, adj)
    b = max(db, key=db.get)
    path, cur = [], b
    while cur is not None:
        path.append(cur)
        cur = pb[cur]
    return path[::-1]


def _smooth(points, window=3):
    n = len(points)
    if n <= 2:
        return points
    h = window // 2
    out = [points[0].copy()]
    for i in range(1, n - 1):
        sub = points[max(0, i - h): min(n, i + h + 1)]
        out.append(sum(sub, Vector()) / len(sub))
    out.append(points[-1].copy())
    return out


def _resample(points, count):
    if len(points) < 2 or count < 2:
        return points
    dists = [0.0]
    for i in range(1, len(points)):
        dists.append(dists[-1] + (points[i] - points[i - 1]).length)
    step = dists[-1] / (count - 1)
    out, idx = [], 0
    for j in range(count):
        t = j * step
        while idx < len(dists) - 2 and dists[idx + 1] < t:
            idx += 1
        d0, d1 = dists[idx], dists[idx + 1]
        f = 0.0 if abs(d1 - d0) < 1e-6 else max(0.0, min(1.0, (t - d0) / (d1 - d0)))
        out.append(points[idx].lerp(points[idx + 1], f))
    return out


def _frames(points):
    m = len(points)
    tans = []
    for i in range(m):
        t = points[min(i + 1, m - 1)] - points[max(i - 1, 0)]
        tans.append(t.normalized())
    t0 = tans[0]
    ref = Vector((1.0, 0.0, 0.0)) if abs(t0.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    n0 = t0.cross(ref).normalized()
    frames = [(t0, n0, t0.cross(n0).normalized())]
    for i in range(1, m):
        tp, np_, bp = frames[-1]
        tc = tans[i]
        axis = tp.cross(tc)
        if axis.length < 1e-6:
            frames.append((tc, np_.copy(), bp.copy()))
            continue
        axis.normalize()
        ang = math.acos(max(-1.0, min(1.0, tp.dot(tc))))
        nc = (Matrix.Rotation(ang, 4, axis) @ np_).normalized()
        frames.append((tc, nc, tc.cross(nc).normalized()))
    return frames


def build_box_tube_cover(context, source, opts) -> bpy.types.Object | None:
    """Segmented box tubes along each island's centerline (+ branches), one object."""
    bm = bmesh.new()
    bm.from_mesh(source.data)
    bm.verts.ensure_lookup_table()
    adj = _adjacency(bm)
    mw = source.matrix_world.copy()
    out = bmesh.new()
    uv = out.loops.layers.uv.new("UVMap")
    made = False
    segments = max(2, int(opts.box_tube_segments))

    for island in _islands(bm):
        main = _centerline(island, adj)
        if len(main) < 2:
            continue
        on_path = set(main)
        paths = [main]
        while True:
            dist, parent = _dijkstra(list(on_path), island, adj)
            far = max(dist, key=dist.get)
            avg = sum(dist.values()) / len(dist)
            if dist[far] <= max(2.5 * avg, 1.2):
                break
            branch, cur = [], far
            while cur is not None and cur not in on_path:
                branch.append(cur)
                cur = parent[cur]
            if cur is not None:
                branch.append(cur)
            if len(branch) < 2:
                break
            branch.reverse()
            paths.append(branch)
            on_path.update(branch)

        data = []
        for path in paths:
            pts = _resample(_smooth([mw @ bm.verts[i].co for i in path]), segments)
            if len(pts) >= 2:
                data.append((pts, _frames(pts)))
        if not data:
            continue
        ws = [[0.0] * len(p) for p, _f in data]
        hs = [[0.0] * len(p) for p, _f in data]
        for vi in island:
            co = mw @ bm.verts[vi].co
            best = (float("inf"), 0, 0)
            for pi, (pts, _f) in enumerate(data):
                for ti, pt in enumerate(pts):
                    d = (co - pt).length
                    if d < best[0]:
                        best = (d, pi, ti)
            _d, pi, ti = best
            off = co - data[pi][0][ti]
            _t, nf, bf = data[pi][1][ti]
            ws[pi][ti] = max(ws[pi][ti], abs(off.dot(nf)))
            hs[pi][ti] = max(hs[pi][ti], abs(off.dot(bf)))

        for pi, (pts, frames) in enumerate(data):
            m = len(pts)
            ring = []
            for i in range(m):
                lo, hi = max(0, i - 2), min(m, i + 3)
                if opts.box_tube_auto_fit:
                    wv = [x for x in ws[pi][lo:hi] if x > 0.0]
                    hv = [x for x in hs[pi][lo:hi] if x > 0.0]
                    w = max(0.01, (max(wv) if wv else opts.box_tube_width / 2.0) * 1.05)
                    h = max(0.01, (max(hv) if hv else opts.box_tube_height / 2.0) * 1.05)
                else:
                    w, h = opts.box_tube_width / 2.0, opts.box_tube_height / 2.0
                q = pts[i]
                _t, n, b = frames[i]
                ring.extend(out.verts.new(p) for p in (q - w * n - h * b, q + w * n - h * b,
                                                       q + w * n + h * b, q - w * n + h * b))
            faces = []
            for i in range(m - 1):
                a, c = 4 * i, 4 * (i + 1)
                for s in range(4):
                    s1 = (s + 1) % 4
                    faces.append(out.faces.new((ring[a + s], ring[a + s1], ring[c + s1], ring[c + s])))
            faces.append(out.faces.new((ring[3], ring[2], ring[1], ring[0])))
            k = 4 * (m - 1)
            faces.append(out.faces.new((ring[k], ring[k + 1], ring[k + 2], ring[k + 3])))
            for fi, face in enumerate(faces):
                if fi < 4 * (m - 1):
                    seg, side = divmod(fi, 4)
                    u0, u1 = seg / (m - 1), (seg + 1) / (m - 1)
                    v0, v1 = side / 4.0, (side + 1) / 4.0
                    coords = ((u0, v0), (u0, v1), (u1, v1), (u1, v0))
                else:
                    coords = ((0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0))
                for lp, co in zip(face.loops, coords):
                    lp[uv].uv = co
            made = True
    bm.free()
    if not made:
        out.free()
        return None
    mesh = bpy.data.meshes.new("Box_Tube_Cover_Mesh")
    out.to_mesh(mesh)
    out.free()
    for poly in mesh.polygons:
        poly.use_smooth = False
    if source.active_material is not None:
        mesh.materials.append(source.active_material)
    obj = bpy.data.objects.new("Box tube cover", mesh)
    (context.collection or context.scene.collection).objects.link(obj)
    target = getattr(opts, "box_tube_target", None)
    if target is not None:
        mod = obj.modifiers.new(name="Shrinkwrap", type="SHRINKWRAP")
        mod.target = target
        mod.offset = opts.box_tube_shrinkwrap_offset
        mod.wrap_method = "NEAREST_SURFACEPOINT"
    return obj
