"""Single-batch Signed-Distance-Field (SDF) rounded-rect shader for Blender 5.2+ GPU."""

from __future__ import annotations

import gpu
from gpu_extras.batch import batch_for_shader

RGBA = tuple[float, float, float, float]

_VERT_SRC = """
void main() {
    gl_Position = ModelViewProjectionMatrix * vec4(pos, 0.0, 1.0);
    v_pos = pos;
    v_center = rect_center;
    v_half = rect_half;
    v_radius = radius;
    v_border_w = border_width;
    v_fill = fill_color;
    v_border = border_color;
}
"""

_FRAG_SRC = """
float sdRoundedBox(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

void main() {
    float r = min(v_radius, min(v_half.x, v_half.y));
    float d = sdRoundedBox(v_pos - v_center, v_half, r);
    float outer_alpha = 1.0 - smoothstep(-0.75, 0.75, d);
    if (outer_alpha <= 0.001) {
        discard;
    }

    vec4 col = v_fill;
    if (v_border_w > 0.0 && v_border.a > 0.001) {
        float inner_d = d + v_border_w;
        float border_mix = smoothstep(-0.75, 0.75, inner_d);
        col = mix(v_fill, v_border, border_mix);
    }
    fragColor = vec4(col.rgb, col.a * outer_alpha);
}
"""


class SDFBatchRenderer:
    """Packs all rounded rects, pills, borders, and circles into one GPU draw call."""

    _cached_shader: gpu.types.GPUShader | None = None

    def __init__(self) -> None:
        self._pos: list[tuple[float, float]] = []
        self._center: list[tuple[float, float]] = []
        self._half: list[tuple[float, float]] = []
        self._radius: list[float] = []
        self._border_w: list[float] = []
        self._fill: list[RGBA] = []
        self._border: list[RGBA] = []
        self._batch = None
        self._dirty = True

    @classmethod
    def get_shader(cls) -> gpu.types.GPUShader:
        if cls._cached_shader is not None:
            return cls._cached_shader

        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant("MAT4", "ModelViewProjectionMatrix")

        info.vertex_in(0, "VEC2", "pos")
        info.vertex_in(1, "VEC2", "rect_center")
        info.vertex_in(2, "VEC2", "rect_half")
        info.vertex_in(3, "FLOAT", "radius")
        info.vertex_in(4, "FLOAT", "border_width")
        info.vertex_in(5, "VEC4", "fill_color")
        info.vertex_in(6, "VEC4", "border_color")

        iface = gpu.types.GPUStageInterfaceInfo("fdt_sdf_ui_iface")
        iface.smooth("VEC2", "v_pos")
        iface.flat("VEC2", "v_center")
        iface.flat("VEC2", "v_half")
        iface.flat("FLOAT", "v_radius")
        iface.flat("FLOAT", "v_border_w")
        iface.flat("VEC4", "v_fill")
        iface.flat("VEC4", "v_border")
        info.vertex_out(iface)

        info.fragment_out(0, "VEC4", "fragColor")
        info.vertex_source(_VERT_SRC)
        info.fragment_source(_FRAG_SRC)

        cls._cached_shader = gpu.shader.create_from_info(info)
        return cls._cached_shader

    @classmethod
    def clear_shader_cache(cls) -> None:
        cls._cached_shader = None

    def clear(self) -> None:
        self._pos.clear()
        self._center.clear()
        self._half.clear()
        self._radius.clear()
        self._border_w.clear()
        self._fill.clear()
        self._border.clear()
        self._batch = None
        self._dirty = True

    def add_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: RGBA,
        radius: float = 0.0,
        border_color: RGBA = (0.0, 0.0, 0.0, 0.0),
        border_width: float = 0.0,
        prepend: bool = False,
    ) -> None:
        if w <= 0.5 or h <= 0.5:
            return
        cx = x + w * 0.5
        cy = y + h * 0.5
        hx = w * 0.5
        hy = h * 0.5
        # Pad quad by 1px so SDF anti-aliasing fringe never clips at quad edges
        x0, y0 = x - 1.0, y - 1.0
        x1, y1 = x + w + 1.0, y + h + 1.0
        quad = [
            (x0, y0),
            (x1, y0),
            (x1, y1),
            (x0, y0),
            (x1, y1),
            (x0, y1),
        ]
        if prepend:
            self._pos[0:0] = quad
            self._center[0:0] = [(cx, cy)] * 6
            self._half[0:0] = [(hx, hy)] * 6
            self._radius[0:0] = [float(radius)] * 6
            self._border_w[0:0] = [float(border_width)] * 6
            self._fill[0:0] = [fill] * 6
            self._border[0:0] = [border_color] * 6
        else:
            self._pos.extend(quad)
            self._center.extend(((cx, cy),) * 6)
            self._half.extend(((hx, hy),) * 6)
            self._radius.extend((float(radius),) * 6)
            self._border_w.extend((float(border_width),) * 6)
            self._fill.extend((fill,) * 6)
            self._border.extend((border_color,) * 6)
        self._dirty = True

    def draw(self) -> None:
        if not self._pos:
            return
        shader = self.get_shader()
        if self._dirty or self._batch is None:
            self._batch = batch_for_shader(
                shader,
                "TRIS",
                {
                    "pos": self._pos,
                    "rect_center": self._center,
                    "rect_half": self._half,
                    "radius": self._radius,
                    "border_width": self._border_w,
                    "fill_color": self._fill,
                    "border_color": self._border,
                },
            )
            self._dirty = False

        gpu.state.blend_set("ALPHA")
        shader.bind()
        shader.uniform_float("ModelViewProjectionMatrix", gpu.matrix.get_projection_matrix())
        self._batch.draw(shader)
        gpu.state.blend_set("NONE")
