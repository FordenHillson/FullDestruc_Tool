"""Operator registration for FullDestruc_Tool."""

from . import apple_bite_ops, batch_ops, brick_ops, fracture_ops, material_picker, rebar_ops, rename_ops, tools_ops, zone_ops


def register():
    material_picker.register()
    apple_bite_ops.register()
    zone_ops.register()
    rename_ops.register()
    rebar_ops.register()
    tools_ops.register()
    batch_ops.register()
    brick_ops.register()
    fracture_ops.register()


def unregister():
    fracture_ops.unregister()
    brick_ops.unregister()
    batch_ops.unregister()
    tools_ops.unregister()
    rebar_ops.unregister()
    rename_ops.unregister()
    zone_ops.unregister()
    apple_bite_ops.unregister()
    material_picker.unregister()
