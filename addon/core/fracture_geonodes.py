"""Roughness / chipped-edge Geometry Nodes group for Fracture (Step 1 preview).

Ported from Red Panda ``RP_Fracture/GeoNode_Utils.py`` — only the fracture parts
(``create_roughness_geonode`` + the Blender 5.x enum/menu-socket helpers). The
Apple Bite groups are intentionally not ported: FullDestruc has its own.

Group pipeline (top → bottom): Mesh→Volume → Volume→Mesh → Set Position (4D noise +
swell) → Mesh→Volume (Voxel Amount) → Volume→Mesh → Triangulate → [Merge by Distance]
→ Switch (Enable Damage) → UVMap0 → Set Material (inner) → ``RP_Is_Inner`` = 1 →
Transform (Scale Front Only / Scale Global) → [Mesh Boolean ∩ target | Flip switch].

The live sliders are ``Value`` nodes with fixed names (``input_scale`` …) so property
updates can write them directly without rebuilding the tree.
"""

from __future__ import annotations

import bpy

from . import geonodes

GROUP_NAME = "FDT_Fracture_Roughness"
GROUP_NAME_NOBOOL = "FDT_Fracture_Roughness_NoBool"
GROUP_NAMES = (GROUP_NAME, GROUP_NAME_NOBOOL)

INNER_ATTR = "RP_Is_Inner"  # same attribute name as Red Panda so RP scenes stay compatible

_MODE_ALIASES = {
    "VOXEL_AMOUNT": ("Amount", "Voxel Amount", "VOXEL_AMOUNT"),
    "VOXEL_SIZE": ("Size", "Voxel Size", "VOXEL_SIZE"),
    "GRID": ("Grid", "GRID"),
}


def set_resolution_mode(node, mode):
    """Set resolution mode: node property (<=4.x) or menu socket (5.x+)."""
    if hasattr(node, "resolution_mode"):
        node.resolution_mode = mode
        return
    sock = node.inputs.get("Resolution Mode")
    if sock is None:
        return
    for name in _MODE_ALIASES.get(mode, (mode,)):
        try:
            sock.default_value = name
            return
        except (TypeError, ValueError):
            continue


def set_node_menu(node, prop, socket_name, value):
    """Set an enum: node property (<=4.x) or menu socket (5.x+)."""
    if hasattr(node, prop):
        setattr(node, prop, value)
        return
    sock = node.inputs.get(socket_name)
    if sock is None:
        return
    for name in (value.replace("_", " ").title(), value):
        try:
            sock.default_value = name
            return
        except (TypeError, ValueError):
            continue


_SOLVER_ALIASES = {"FAST": ("FLOAT", "FAST"), "FLOAT": ("FLOAT", "FAST"), "EXACT": ("EXACT",), "MANIFOLD": ("MANIFOLD",)}


def apply_solver(owner, solver: str) -> None:
    """Set a Boolean solver on a modifier / GN node. RP's ``FAST`` is ``FLOAT`` in Blender 4.5+."""
    for ident in _SOLVER_ALIASES.get(solver, (solver,)):
        try:
            owner.solver = ident
            return
        except (TypeError, AttributeError):
            continue


def set_modifier_input(mod, socket_name: str, value) -> bool:
    """Assign a GN modifier input by UI socket name (Blender 5.2: via ``set_modifier_socket``).

    ``geonodes.set_modifier_socket`` writes ``inputs[id]["value"]``; pointer sockets
    (Object / Material) may additionally need the RNA ``.value`` attribute, so it is
    set too when available. Returns True when the socket exists.
    """
    group = getattr(mod, "node_group", None)
    if group is None:
        return False
    ident = None
    for item in group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == socket_name:
            ident = item.identifier
            break
    if ident is None:
        return False
    try:
        geonodes.set_modifier_socket(mod, socket_name, value)
    except Exception:
        pass
    props = getattr(mod, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    item = getattr(inputs, ident, None) if inputs is not None else None
    if item is not None and hasattr(item, "value"):
        try:
            item.value = value
        except (TypeError, AttributeError):
            pass
    return True


def get_modifier_input(mod, socket_name: str):
    group = getattr(mod, "node_group", None)
    if group is None:
        return None
    for item in group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == socket_name:
            props = getattr(mod, "properties", None)
            inputs = getattr(props, "inputs", None) if props is not None else None
            sock = getattr(inputs, item.identifier, None) if inputs is not None else None
            if sock is not None and hasattr(sock, "value"):
                return sock.value
            try:
                return mod[item.identifier]
            except (KeyError, TypeError):
                return None
    return None


def _store_float_type(node):
    items = [i.identifier for i in node.bl_rna.properties["data_type"].enum_items]
    if "FLOAT" in items:
        node.data_type = "FLOAT"


def create_roughness_geonode(settings, include_boolean: bool = True) -> bpy.types.NodeTree:
    """Build (or reuse) the roughness group. Reused only when all named nodes exist."""
    node_group_name = GROUP_NAME if include_boolean else GROUP_NAME_NOBOOL
    grp = bpy.data.node_groups.get(node_group_name)
    if grp is not None:
        required = {"input_swell", "set_inner_material"}
        if not include_boolean:
            required.add("input_merge_distance")
        if all(name in grp.nodes for name in required):
            return grp
        bpy.data.node_groups.remove(grp)

    group = bpy.data.node_groups.new(node_group_name, "GeometryNodeTree")
    group.interface.clear()
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Inner Material", in_out="INPUT", socket_type="NodeSocketMaterial")
    group.interface.new_socket(name="Target Object", in_out="INPUT", socket_type="NodeSocketObject")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes = group.nodes
    links = group.links
    nodes.clear()

    input_node = nodes.new("NodeGroupInput")
    input_node.location = (-800, 0)
    output_node = nodes.new("NodeGroupOutput")
    output_node.location = (2500, 50)

    scale_node = nodes.new("ShaderNodeValue")
    scale_node.name = "input_scale"
    scale_node.outputs[0].default_value = settings.noise_scale
    scale_node.location = (-600, -200)

    rough_node = nodes.new("ShaderNodeValue")
    rough_node.name = "input_roughness"
    rough_node.outputs[0].default_value = getattr(settings, "noise_amplitude", 2.0)
    rough_node.location = (-400, -200)

    mesh_to_vol1 = nodes.new("GeometryNodeMeshToVolume")
    mesh_to_vol1.location = (-600, 0)
    set_resolution_mode(mesh_to_vol1, "VOXEL_AMOUNT")
    val1 = mesh_to_vol1.inputs.get("Voxel Amount")
    if val1:
        val1.default_value = 64.0
    val2 = mesh_to_vol1.inputs.get("Interior Band Width")
    if val2:
        val2.default_value = 0.2

    vol_to_mesh1 = nodes.new("GeometryNodeVolumeToMesh")
    vol_to_mesh1.location = (-400, 0)
    set_resolution_mode(vol_to_mesh1, "GRID")
    val3 = vol_to_mesh1.inputs.get("Threshold")
    if val3:
        val3.default_value = 0.1

    set_pos = nodes.new("GeometryNodeSetPosition")
    set_pos.location = (-200, 0)

    voxel_amount_node = nodes.new("ShaderNodeValue")
    voxel_amount_node.name = "input_voxel_amount"
    voxel_amount_node.label = "Voxel Amount"
    voxel_amount_node.outputs[0].default_value = float(getattr(settings, "voxel_amount", 30))
    voxel_amount_node.location = (-150, -250)
    voxel_amount_node.use_custom_color = True
    voxel_amount_node.color = (0.2, 0.5, 0.8)

    mesh_to_vol2 = nodes.new("GeometryNodeMeshToVolume")
    mesh_to_vol2.name = "mesh_to_vol2"
    mesh_to_vol2.location = (0, 0)
    set_resolution_mode(mesh_to_vol2, "VOXEL_AMOUNT")
    val4 = mesh_to_vol2.inputs.get("Interior Band Width")
    if val4:
        val4.default_value = 10.0

    chipped_node = nodes.new("ShaderNodeValue")
    chipped_node.name = "input_chipped"
    chipped_node.label = "Chipped"
    chipped_node.outputs[0].default_value = getattr(settings, "chipped_amount", 0.0)
    chipped_node.location = (-150, -100)
    chipped_node.use_custom_color = True
    chipped_node.color = (0.8, 0.2, 0.3)

    vol_to_mesh2 = nodes.new("GeometryNodeVolumeToMesh")
    vol_to_mesh2.location = (200, 0)
    set_resolution_mode(vol_to_mesh2, "GRID")
    val6 = vol_to_mesh2.inputs.get("Threshold")
    if val6:
        val6.default_value = 0.1

    triangulate = nodes.new("GeometryNodeTriangulate")
    triangulate.location = (400, 100)
    set_node_menu(triangulate, "quad_method", "Quad Method", "SHORTEST_DIAGONAL")
    set_node_menu(triangulate, "ngon_method", "N-gon Method", "BEAUTY")

    merge_node = None
    merge_distance_node = None
    if not include_boolean:
        merge_distance_node = nodes.new("ShaderNodeValue")
        merge_distance_node.name = "input_merge_distance"
        merge_distance_node.label = "Merge Distance"
        merge_distance_node.outputs[0].default_value = getattr(settings, "merge_distance", 0.3)
        merge_distance_node.location = (550, -50)
        merge_distance_node.use_custom_color = True
        merge_distance_node.color = (0.3, 0.7, 0.4)

        merge_node = nodes.new("GeometryNodeMergeByDistance")
        merge_node.name = "merge_by_distance"
        merge_node.location = (550, 100)

    adv_switch = nodes.new("GeometryNodeSwitch")
    adv_switch.name = "adv_switch"
    if hasattr(adv_switch, "input_type"):
        adv_switch.input_type = "GEOMETRY"
    adv_switch.location = (700, 100)
    sw_input = adv_switch.inputs.get("Switch") or adv_switch.inputs[0]
    sw_input.default_value = bool(getattr(settings, "use_chipped_edge", False))

    store_named = nodes.new("GeometryNodeStoreNamedAttribute")
    store_named.location = (800, 100)
    store_named.domain = "CORNER"
    if "FLOAT2" in [i.identifier for i in store_named.bl_rna.properties["data_type"].enum_items]:
        store_named.data_type = "FLOAT2"
    else:
        store_named.data_type = "FLOAT_VECTOR"
    store_named.inputs["Name"].default_value = "UVMap0"

    set_mat = nodes.new("GeometryNodeSetMaterial")
    set_mat.name = "set_inner_material"
    set_mat.location = (1000, 100)

    obj_info = nodes.new("GeometryNodeObjectInfo")
    obj_info.location = (1000, -100)
    obj_info.transform_space = "RELATIVE"

    transform_geom = nodes.new("GeometryNodeTransform")
    transform_geom.location = (2300, -100)

    target_scale_val = nodes.new("ShaderNodeValue")
    target_scale_val.name = "input_target_scale"
    target_scale_val.outputs[0].default_value = max(0.01, 1.0 - settings.target_scale)
    target_scale_val.location = (1600, -250)

    global_scale_val = nodes.new("ShaderNodeValue")
    global_scale_val.name = "input_global_scale"
    global_scale_val.outputs[0].default_value = settings.global_scale
    global_scale_val.location = (1750, -250)

    global_scale_math = nodes.new("ShaderNodeVectorMath")
    global_scale_math.operation = "SCALE"
    global_scale_math.location = (2000, -100)

    bbox = nodes.new("GeometryNodeBoundBox")
    bbox.location = (1000, -400)

    sub_dim = nodes.new("ShaderNodeVectorMath")
    sub_dim.operation = "SUBTRACT"
    sub_dim.location = (1150, -400)

    sep_xyz = nodes.new("ShaderNodeSeparateXYZ")
    sep_xyz.location = (1300, -400)

    def _compare(op, loc):
        node = nodes.new("FunctionNodeCompare")
        node.data_type = "FLOAT"
        node.operation = op
        node.location = loc
        return node

    def _and(loc):
        node = nodes.new("FunctionNodeBooleanMath")
        node.operation = "AND"
        node.location = loc
        return node

    comp_xy = _compare("LESS_THAN", (1450, -400))
    comp_xz = _compare("LESS_THAN", (1450, -550))
    and_x = _and((1650, -450))
    comp_yx = _compare("LESS_EQUAL", (1450, -700))
    comp_yz = _compare("LESS_THAN", (1450, -850))
    and_y = _and((1650, -750))
    comp_zx = _compare("LESS_EQUAL", (1450, -1000))
    comp_zy = _compare("LESS_EQUAL", (1450, -1150))
    and_z = _and((1650, -1050))

    def _float_switch(loc):
        node = nodes.new("GeometryNodeSwitch")
        if hasattr(node, "input_type"):
            node.input_type = "FLOAT"
        node.location = loc
        (node.inputs.get("False") or node.inputs[1]).default_value = 1.0
        return node

    switch_x = _float_switch((1850, -450))
    switch_y = _float_switch((1850, -600))
    switch_z = _float_switch((1850, -750))

    comb_scale = nodes.new("ShaderNodeCombineXYZ")
    comb_scale.location = (2050, -600)

    mesh_bool = None
    if include_boolean:
        mesh_bool = nodes.new("GeometryNodeMeshBoolean")
        mesh_bool.location = (2600, -100)
        set_node_menu(mesh_bool, "operation", "Operation", "INTERSECT")
        apply_solver(mesh_bool, settings.solver)

    noise = nodes.new("ShaderNodeTexNoise")
    noise.name = "noise_texture"
    noise.location = (-600, -100)
    noise.noise_dimensions = "4D"
    if hasattr(noise, "normalize"):
        noise.normalize = True
    if "Detail" in noise.inputs:
        noise.inputs["Detail"].default_value = getattr(settings, "noise_detail", 0.0)

    pos_node = nodes.new("GeometryNodeInputPosition")
    pos_node.location = (-900, -150)

    sub_pos = nodes.new("ShaderNodeVectorMath")
    sub_pos.location = (-750, -150)
    sub_pos.operation = "SUBTRACT"

    sub_math = nodes.new("ShaderNodeVectorMath")
    sub_math.location = (-400, -100)
    sub_math.operation = "SUBTRACT"
    sub_math.inputs[1].default_value = (0.5, 0.5, 0.5)

    scale_math = nodes.new("ShaderNodeVectorMath")
    scale_math.location = (-200, -100)
    scale_math.operation = "SCALE"

    swell_node = nodes.new("ShaderNodeValue")
    swell_node.name = "input_swell"
    swell_node.outputs[0].default_value = getattr(settings, "swell_amount", 0.0)
    swell_node.location = (-400, -250)

    swell_math = nodes.new("ShaderNodeMath")
    swell_math.operation = "MULTIPLY"
    swell_math.location = (-200, -250)

    normal_node = nodes.new("GeometryNodeInputNormal")
    normal_node.location = (-200, -400)

    swell_vec_math = nodes.new("ShaderNodeVectorMath")
    swell_vec_math.operation = "SCALE"
    swell_vec_math.location = (0, -250)

    add_offset = nodes.new("ShaderNodeVectorMath")
    add_offset.operation = "ADD"
    add_offset.location = (150, -150)

    edge_angle = nodes.new("GeometryNodeInputMeshEdgeAngle")
    edge_angle.location = (400, -200)

    compare = _compare("GREATER_THAN", (600, -200))
    compare.inputs[1].default_value = 0.2

    uv_unwrap = nodes.new("GeometryNodeUVUnwrap")
    uv_unwrap.location = (800, -200)
    margin = uv_unwrap.inputs.get("Margin")
    if margin:
        margin.default_value = 0.1

    # --- links -----------------------------------------------------------
    links.new(input_node.outputs["Geometry"], mesh_to_vol1.inputs["Mesh"])
    links.new(mesh_to_vol1.outputs["Volume"], vol_to_mesh1.inputs["Volume"])
    links.new(vol_to_mesh1.outputs["Mesh"], set_pos.inputs["Geometry"])

    links.new(scale_node.outputs[0], noise.inputs["Scale"])
    links.new(noise.outputs["Color"], sub_math.inputs[0])
    links.new(sub_math.outputs[0], scale_math.inputs[0])
    links.new(rough_node.outputs[0], scale_math.inputs["Scale"])

    links.new(noise.outputs["Fac"], swell_math.inputs[0])
    links.new(swell_node.outputs[0], swell_math.inputs[1])
    links.new(normal_node.outputs[0], swell_vec_math.inputs[0])
    links.new(swell_math.outputs[0], swell_vec_math.inputs["Scale"])

    links.new(scale_math.outputs[0], add_offset.inputs[0])
    links.new(swell_vec_math.outputs[0], add_offset.inputs[1])
    links.new(add_offset.outputs[0], set_pos.inputs["Offset"])

    links.new(pos_node.outputs[0], sub_pos.inputs[0])
    links.new(obj_info.outputs["Location"], sub_pos.inputs[1])
    links.new(sub_pos.outputs[0], noise.inputs["Vector"])

    links.new(set_pos.outputs["Geometry"], mesh_to_vol2.inputs["Mesh"])
    if mesh_to_vol2.inputs.get("Interior Band Width"):
        links.new(chipped_node.outputs[0], mesh_to_vol2.inputs["Interior Band Width"])
    if mesh_to_vol2.inputs.get("Voxel Amount"):
        links.new(voxel_amount_node.outputs[0], mesh_to_vol2.inputs["Voxel Amount"])
    links.new(mesh_to_vol2.outputs["Volume"], vol_to_mesh2.inputs["Volume"])
    links.new(vol_to_mesh2.outputs["Mesh"], triangulate.inputs["Mesh"])

    chipped_mesh_out = triangulate.outputs["Mesh"]
    if merge_node:
        merge_in = merge_node.inputs.get("Geometry") or merge_node.inputs.get("Mesh") or merge_node.inputs[0]
        links.new(triangulate.outputs["Mesh"], merge_in)
        dist_in = merge_node.inputs.get("Distance")
        if dist_in and merge_distance_node:
            links.new(merge_distance_node.outputs[0], dist_in)
        chipped_mesh_out = merge_node.outputs.get("Geometry") or merge_node.outputs.get("Mesh") or merge_node.outputs[0]

    links.new(edge_angle.outputs["Unsigned Angle"], compare.inputs[0])
    links.new(compare.outputs["Result"], uv_unwrap.inputs["Seam"])

    links.new(input_node.outputs["Geometry"], adv_switch.inputs.get("False") or adv_switch.inputs[1])
    links.new(chipped_mesh_out, adv_switch.inputs.get("True") or adv_switch.inputs[2])

    links.new(adv_switch.outputs[0], store_named.inputs["Geometry"])
    links.new(uv_unwrap.outputs["UV"], store_named.inputs["Value"])
    links.new(store_named.outputs["Geometry"], set_mat.inputs["Geometry"])

    # Material lives on the node itself: 5.x drops values written to lazy modifier sockets.
    set_mat.inputs["Material"].default_value = getattr(settings, "inner_material", None)

    links.new(input_node.outputs["Target Object"], obj_info.inputs["Object"])

    links.new(input_node.outputs["Geometry"], bbox.inputs["Geometry"])
    links.new(bbox.outputs["Max"], sub_dim.inputs[0])
    links.new(bbox.outputs["Min"], sub_dim.inputs[1])
    links.new(sub_dim.outputs[0], sep_xyz.inputs[0])

    links.new(sep_xyz.outputs["X"], comp_xy.inputs[0])
    links.new(sep_xyz.outputs["Y"], comp_xy.inputs[1])
    links.new(sep_xyz.outputs["X"], comp_xz.inputs[0])
    links.new(sep_xyz.outputs["Z"], comp_xz.inputs[1])
    links.new(comp_xy.outputs["Result"], and_x.inputs[0])
    links.new(comp_xz.outputs["Result"], and_x.inputs[1])

    links.new(sep_xyz.outputs["Y"], comp_yx.inputs[0])
    links.new(sep_xyz.outputs["X"], comp_yx.inputs[1])
    links.new(sep_xyz.outputs["Y"], comp_yz.inputs[0])
    links.new(sep_xyz.outputs["Z"], comp_yz.inputs[1])
    links.new(comp_yx.outputs["Result"], and_y.inputs[0])
    links.new(comp_yz.outputs["Result"], and_y.inputs[1])

    links.new(sep_xyz.outputs["Z"], comp_zx.inputs[0])
    links.new(sep_xyz.outputs["X"], comp_zx.inputs[1])
    links.new(sep_xyz.outputs["Z"], comp_zy.inputs[0])
    links.new(sep_xyz.outputs["Y"], comp_zy.inputs[1])
    links.new(comp_zx.outputs["Result"], and_z.inputs[0])
    links.new(comp_zy.outputs["Result"], and_z.inputs[1])

    links.new(and_x.outputs[0], switch_x.inputs[0])
    links.new(and_y.outputs[0], switch_y.inputs[0])
    links.new(and_z.outputs[0], switch_z.inputs[0])

    for sw in (switch_x, switch_y, switch_z):
        links.new(target_scale_val.outputs[0], sw.inputs.get("True") or sw.inputs[2])

    links.new(switch_x.outputs[0], comb_scale.inputs["X"])
    links.new(switch_y.outputs[0], comb_scale.inputs["Y"])
    links.new(switch_z.outputs[0], comb_scale.inputs["Z"])

    store_is_inner = nodes.new("GeometryNodeStoreNamedAttribute")
    store_is_inner.location = (1150, 100)
    store_is_inner.domain = "FACE"
    store_is_inner.inputs["Name"].default_value = INNER_ATTR
    _store_float_type(store_is_inner)
    store_is_inner.inputs["Value"].default_value = 1.0

    links.new(set_mat.outputs["Geometry"], store_is_inner.inputs["Geometry"])
    links.new(store_is_inner.outputs["Geometry"], transform_geom.inputs["Geometry"])

    links.new(comb_scale.outputs[0], global_scale_math.inputs[0])
    links.new(global_scale_val.outputs[0], global_scale_math.inputs["Scale"])
    links.new(global_scale_math.outputs[0], transform_geom.inputs["Scale"])

    if include_boolean:
        store_is_outer = nodes.new("GeometryNodeStoreNamedAttribute")
        store_is_outer.location = (1150, -200)
        store_is_outer.domain = "FACE"
        store_is_outer.inputs["Name"].default_value = INNER_ATTR
        _store_float_type(store_is_outer)
        store_is_outer.inputs["Value"].default_value = 0.0

        links.new(obj_info.outputs["Geometry"], store_is_outer.inputs["Geometry"])
        bool_in = mesh_bool.inputs.get("Mesh 2") or mesh_bool.inputs.get("Mesh") or mesh_bool.inputs[0]
        links.new(transform_geom.outputs["Geometry"], bool_in)
        links.new(store_is_outer.outputs["Geometry"], bool_in)

        hole_tol = mesh_bool.inputs.get("Hole Tolerant")
        if hole_tol:
            hole_tol.default_value = True
        elif hasattr(mesh_bool, "use_hole_tolerant"):
            mesh_bool.use_hole_tolerant = True

        links.new(mesh_bool.outputs[0], output_node.inputs[0])
    else:
        # Flip switch: False = pass-through (outward normals), True = flipped ("see inside")
        flip_face = nodes.new("GeometryNodeFlipFaces")
        flip_face.name = "flip_face_node"
        flip_face.location = (2500, 50)

        flip_switch = nodes.new("GeometryNodeSwitch")
        flip_switch.name = "flip_face_switch"
        if hasattr(flip_switch, "input_type"):
            flip_switch.input_type = "GEOMETRY"
        flip_switch.location = (2650, 50)
        (flip_switch.inputs.get("Switch") or flip_switch.inputs[0]).default_value = False

        output_node.location = (2800, 50)
        links.new(transform_geom.outputs["Geometry"], flip_switch.inputs.get("False") or flip_switch.inputs[1])
        links.new(transform_geom.outputs["Geometry"], flip_face.inputs[0])
        links.new(flip_face.outputs[0], flip_switch.inputs.get("True") or flip_switch.inputs[2])
        links.new(flip_switch.outputs[0], output_node.inputs[0])

    return group


# ---------------------------------------------------------------------------
# Live updates (called from property update callbacks)
# ---------------------------------------------------------------------------


def _set_value(nodes, name, value) -> None:
    node = nodes.get(name)
    if node is not None:
        node.outputs[0].default_value = value


def sync_roughness_groups(settings) -> None:
    """Push the live slider values into every existing roughness group."""
    for grp_name in GROUP_NAMES:
        group = bpy.data.node_groups.get(grp_name)
        if group is None:
            continue
        nodes = group.nodes
        _set_value(nodes, "input_scale", settings.noise_scale)
        _set_value(nodes, "input_roughness", settings.noise_amplitude)
        _set_value(nodes, "input_voxel_amount", float(settings.voxel_amount))
        _set_value(nodes, "input_merge_distance", float(settings.merge_distance))
        _set_value(nodes, "input_target_scale", max(0.001, 1.0 - settings.target_scale))
        _set_value(nodes, "input_global_scale", settings.global_scale)
        _set_value(nodes, "input_swell", settings.swell_amount)
        sw = nodes.get("adv_switch")
        if sw is not None:
            (sw.inputs.get("Switch") or sw.inputs[0]).default_value = bool(settings.use_chipped_edge)


def sync_inner_material(settings) -> None:
    """Drive the Set Material node inside the groups directly."""
    for grp_name in GROUP_NAMES:
        group = bpy.data.node_groups.get(grp_name)
        node = group.nodes.get("set_inner_material") if group else None
        if node is not None:
            node.inputs["Material"].default_value = settings.inner_material
            group.update_tag()


def sync_solver(settings) -> None:
    for grp_name in GROUP_NAMES:
        group = bpy.data.node_groups.get(grp_name)
        if group is None:
            continue
        for node in group.nodes:
            if node.bl_idname == "GeometryNodeMeshBoolean":
                apply_solver(node, settings.solver)
