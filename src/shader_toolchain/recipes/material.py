"""Shared passes for the mesh material family, in HLSL dependency order."""

PIXEL_PASSES = (
    "material_features",
    "material_coverage",
    "material_utility_passes",
    "material_normals",
    "material_visualization",
    "material_surface",
    "material_gbuffer",
    "material_shadows",
    "material_lighting",
    "material_preview",
    "material_forward",
    "material_laser",
    "material_effects",
    "material_cluster",
    "material_probes",
    "material_local_lights",
    "material_water",
    "material_glass",
)
