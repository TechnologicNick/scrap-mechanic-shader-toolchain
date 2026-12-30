"""Cross-check D3D11 sampler readback with the renderer's startup table."""

from __future__ import annotations

from .reconstruct import ToolchainError

# D3D11_FILTER and anisotropy for the six s3 choices in renderer order.
FILTERS = {
    "bilinear": (0x14, 1),
    "trilinear": (0x15, 1),
    "2x": (0x55, 2),
    "4x": (0x55, 4),
    "8x": (0x55, 8),
    "16x": (0x55, 16),
}


def expected_states(setting: str) -> list[dict | None]:
    """D3D11 enum values. Wrap, mirror and clamp are 1, 2 and 3."""
    if setting not in FILTERS:
        raise ToolchainError(f"unknown game filtering setting {setting!r}")
    filtering, anisotropy = FILTERS[setting]
    texture = {"filter": filtering, "address": [1, 1, 1]}
    if anisotropy > 1:
        texture["anisotropy"] = anisotropy
    return [
        {"filter": 0, "address": [1, 1, 1]},
        {"filter": 0, "address": [3, 3, 3]},
        {"filter": 0, "address": [2, 2, 1]},
        texture,
        {"filter": 0x15, "address": [1, 3, 1]},
        {"filter": 0x15, "address": [1, 2, 1]},
        {"filter": 0x15, "address": [3, 3, 3]},
        {"filter": 0x15, "address": [3, 1, 1]},
        {"filter": 0x15, "address": [3, 2, 1]},
        {"filter": 0x15, "address": [2, 1, 1]},
        {"filter": 0x15, "address": [2, 3, 1]},
        {"filter": 0x15, "address": [2, 2, 2]},
        {"filter": 0x95, "address": [3, 3, 3], "comparison": 7},
        {"filter": 0x80, "address": [3, 3, 3], "comparison": 7},
        None, None,
    ]


def verify_samplers(report: dict, setting: str | None) -> None:
    if report.get("game_samplers") != setting or (
        setting is not None and report.get("sampler_states") != expected_states(setting)
    ):
        raise ToolchainError("D3D11 sampler readback differs from the requested game settings")
