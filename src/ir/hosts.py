"""Host-module metadata for the portable stdlib surface.

The mer stdlib is portable: mer code imports portable host modules such as
``"pyray"`` and ``"random"``, and each backend maps that surface onto its own
target library (raylib-go / a WebGL wrapper, etc.).  This module is the single
source of truth for the *portable* signatures and types; backends only supply
the target-specific calls and types.

All host signatures are written in mer-facing IR types.  They deliberately use
``i32``/``f64`` instead of ``i32``/``f32``-style native widths where the Python
API was dynamically typed, so mer source does not get surprised by implicit
narrowing; the Go backend narrows at the raylib boundary.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.ir.types import BOOL, F64, I32, STRING, UNIT, ExternalT, IType


@dataclass(frozen=True)
class HostType:
    name: str
    fields: tuple[tuple[str, IType], ...]
    ctor_params: tuple[IType, ...] | None = None

    def field_type(self, name: str) -> IType | None:
        for fname, ftype in self.fields:
            if fname == name:
                return ftype
        return None


@dataclass(frozen=True)
class HostFunc:
    params: tuple[IType, ...]
    ret: IType


@dataclass(frozen=True)
class HostConst:
    type: IType


# --------------------------------------------------------------- pyray types

_VECTOR2 = ExternalT("pyray", "Vector2")
_RECTANGLE = ExternalT("pyray", "Rectangle")
_COLOR = ExternalT("pyray", "Color")


# Raylib colour constants, in source (pyray) spelling.  Each entry is
# (name, r, g, b, a, Go constant name).
PYRAY_COLORS: dict[str, tuple[int, int, int, int, str]] = {
    "LIGHTGRAY": (200, 200, 200, 255, "LightGray"),
    "GRAY": (130, 130, 130, 255, "Gray"),
    "DARKGRAY": (80, 80, 80, 255, "DarkGray"),
    "YELLOW": (253, 249, 0, 255, "Yellow"),
    "GOLD": (255, 203, 0, 255, "Gold"),
    "ORANGE": (255, 161, 0, 255, "Orange"),
    "PINK": (255, 109, 194, 255, "Pink"),
    "RED": (230, 41, 55, 255, "Red"),
    "MAROON": (190, 33, 55, 255, "Maroon"),
    "GREEN": (0, 228, 48, 255, "Green"),
    "LIME": (0, 158, 47, 255, "Lime"),
    "DARKGREEN": (0, 117, 44, 255, "DarkGreen"),
    "SKYBLUE": (102, 191, 255, 255, "SkyBlue"),
    "BLUE": (0, 121, 241, 255, "Blue"),
    "DARKBLUE": (0, 82, 172, 255, "DarkBlue"),
    "PURPLE": (200, 122, 255, 255, "Purple"),
    "VIOLET": (135, 60, 190, 255, "Violet"),
    "DARKPURPLE": (112, 31, 126, 255, "DarkPurple"),
    "BEIGE": (211, 176, 131, 255, "Beige"),
    "BROWN": (127, 106, 79, 255, "Brown"),
    "DARKBROWN": (76, 63, 47, 255, "DarkBrown"),
    "WHITE": (255, 255, 255, 255, "White"),
    "BLACK": (0, 0, 0, 255, "Black"),
    "BLANK": (0, 0, 0, 0, "Blank"),
    "MAGENTA": (255, 0, 255, 255, "Magenta"),
    "RAYWHITE": (245, 245, 245, 255, "RayWhite"),
}


HOST_TYPES: dict[str, dict[str, HostType]] = {
    "pyray": {
        "Vector2": HostType(
            "Vector2",
            (("x", F64), ("y", F64)),
            (F64, F64),
        ),
        "Rectangle": HostType(
            "Rectangle",
            (("x", F64), ("y", F64), ("width", F64), ("height", F64)),
            (F64, F64, F64, F64),
        ),
        "Color": HostType(
            "Color",
            (("r", I32), ("g", I32), ("b", I32), ("a", I32)),
            (I32, I32, I32, I32),
        ),
    },
}


HOST_FUNCS: dict[str, dict[str, HostFunc]] = {
    "pyray": {
        "init_window": HostFunc((I32, I32, STRING), UNIT),
        "set_target_fps": HostFunc((I32,), UNIT),
        "window_should_close": HostFunc((), BOOL),
        "begin_drawing": HostFunc((), UNIT),
        "end_drawing": HostFunc((), UNIT),
        "close_window": HostFunc((), UNIT),
        "clear_background": HostFunc((_COLOR,), UNIT),
        "draw_rectangle_v": HostFunc((_VECTOR2, _VECTOR2, _COLOR), UNIT),
        "draw_fps": HostFunc((I32, I32), UNIT),
        "draw_text": HostFunc((STRING, I32, I32, I32, _COLOR), UNIT),
        "draw_circle": HostFunc((I32, I32, F64, _COLOR), UNIT),
        "get_screen_width": HostFunc((), I32),
        "get_screen_height": HostFunc((), I32),
        "get_frame_time": HostFunc((), F64),
        "get_mouse_position": HostFunc((), _VECTOR2),
        "check_collision_point_rec": HostFunc((_VECTOR2, _RECTANGLE), BOOL),
    },
    "random": {
        "random": HostFunc((), F64),
    },
}


HOST_CONSTS: dict[str, dict[str, HostConst]] = {
    "pyray": {
        name: HostConst(ExternalT("pyray", "Color"))
        for name in PYRAY_COLORS
    },
}


def is_host_module(module: str) -> bool:
    return module in HOST_TYPES or module in HOST_FUNCS or module in HOST_CONSTS


def host_type(module: str, name: str) -> HostType | None:
    return HOST_TYPES.get(module, {}).get(name)


def host_field_type(module: str, type_name: str, field_name: str) -> IType | None:
    ht = host_type(module, type_name)
    if ht is None:
        return None
    return ht.field_type(field_name)


def host_func(module: str, name: str) -> HostFunc | None:
    return HOST_FUNCS.get(module, {}).get(name)


def host_const(module: str, name: str) -> HostConst | None:
    return HOST_CONSTS.get(module, {}).get(name)


def host_const_type(module: str, name: str) -> IType | None:
    c = host_const(module, name)
    return c.type if c is not None else None
