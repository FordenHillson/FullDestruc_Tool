"""Operator registration for FullDestruc_Tool."""

from . import (
    apple_bite_ops,
    batch_gamemat_picker,
    batch_ops,
    batch_ui_ops,
    brick_ops,
    damage_ops,
    fracture_ops,
    material_picker,
    rebar_ops,
    tools_ops,
)


def register():
    material_picker.register()
    apple_bite_ops.register()
    batch_ops.register()
    batch_ui_ops.register()
    batch_gamemat_picker.register()
    rebar_ops.register()
    tools_ops.register()
    brick_ops.register()
    fracture_ops.register()
    damage_ops.register()


def unregister():
    damage_ops.unregister()
    fracture_ops.unregister()
    brick_ops.unregister()
    tools_ops.unregister()
    rebar_ops.unregister()
    batch_gamemat_picker.unregister()
    batch_ui_ops.unregister()
    batch_ops.unregister()
    apple_bite_ops.unregister()
    material_picker.unregister()
