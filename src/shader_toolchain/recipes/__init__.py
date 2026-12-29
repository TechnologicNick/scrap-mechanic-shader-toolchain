"""Semantic shader recognition and lifting recipes."""

from .fixed import FIXED_PASSES
from .cmp_water_normal import apply_cmp_water_normal_recipe
from .cmp_water_init_spectrum import apply_cmp_water_init_spectrum_recipe
from .cmp_cluster_to_volumetrics import apply_cmp_cluster_to_volumetrics_recipe
from .cmp_cluster_culling import apply_cmp_cluster_culling_recipe
from .cmp_hzb_hdr import apply_cmp_hzb_hdr_recipe
from .cmp_auto_hdr import apply_cmp_auto_hdr_recipe
from .cmp_depth_bounds import apply_cmp_depth_bounds_recipe
from .cmp_fft_butterfly_shared import apply_cmp_fft_butterfly_shared_recipe
from .cmp_fsr import apply_cmp_fsr_recipe
from .cmp_normal_mips import apply_cmp_normal_mips_recipe
from .cmp_update_reflection import apply_cmp_update_reflection_recipe
from .copy_lut_brightness import apply_copy_lut_brightness_recipe
from .indirect_temporal import apply_indirect_temporal_recipe
from .indirect_cascade_upscale import apply_indirect_cascade_upscale_recipe
from .indirect_light import apply_indirect_light_recipe
from .main_debug_drawer import apply_main_debug_drawer_recipe
from .main_decals import apply_main_decals_recipe
from .main_clutter_impostor import apply_main_clutter_impostor_recipe
from .main_clutter import apply_main_clutter_recipe
from .main_billboard import apply_main_billboard_recipe
from .main_block import apply_main_block_recipe
from .main_asset import apply_main_asset_recipe
from .main_character import apply_main_character_recipe
from .main_particles import apply_main_particles_recipe
from .main_part import apply_main_part_recipe
from .main_voxel_terrain import apply_main_voxel_terrain_recipe
from .main_light import apply_main_light_recipe
from .main_text import apply_main_text_recipe
from .main_slant import apply_main_slant_recipe
from .main_terrain_surface import apply_main_terrain_surface_recipe
from .main_editor_terrain_surface import apply_main_editor_terrain_surface_recipe
from .main_line import apply_main_line_recipe
from .main_impostor import apply_main_impostor_recipe
from .post_composition import apply_post_composition_recipe
from .post_clouds import apply_post_clouds_recipe
from .post_godrays import apply_post_godrays_recipe
from .post_sky import apply_post_sky_recipe
from .post_smaa import apply_post_smaa_recipe
from .post_volumetric import apply_post_volumetric_recipe
from .ssgi_denoise import apply_ssgi_denoise_recipe
from .ssgi_cascade import apply_ssgi_cascade_recipe


_SPECIALIZED = (
    apply_post_godrays_recipe,
    apply_post_composition_recipe,
    apply_post_clouds_recipe,
    apply_copy_lut_brightness_recipe,
    apply_indirect_temporal_recipe,
    apply_indirect_cascade_upscale_recipe,
    apply_indirect_light_recipe,
    apply_cmp_water_normal_recipe,
    apply_cmp_water_init_spectrum_recipe,
    apply_main_debug_drawer_recipe,
    apply_main_decals_recipe,
    apply_main_clutter_impostor_recipe,
    apply_main_clutter_recipe,
    apply_main_billboard_recipe,
    apply_main_block_recipe,
    apply_main_asset_recipe,
    apply_main_character_recipe,
    apply_main_particles_recipe,
    apply_main_part_recipe,
    apply_main_voxel_terrain_recipe,
    apply_main_light_recipe,
    apply_main_text_recipe,
    apply_main_slant_recipe,
    apply_main_terrain_surface_recipe,
    apply_main_editor_terrain_surface_recipe,
    apply_main_line_recipe,
    apply_main_impostor_recipe,
    apply_cmp_cluster_to_volumetrics_recipe,
    apply_cmp_cluster_culling_recipe,
    apply_cmp_hzb_hdr_recipe,
    apply_cmp_auto_hdr_recipe,
    apply_cmp_depth_bounds_recipe,
    apply_cmp_fft_butterfly_shared_recipe,
    apply_cmp_fsr_recipe,
    apply_post_sky_recipe,
    apply_post_smaa_recipe,
    apply_post_volumetric_recipe,
    apply_ssgi_denoise_recipe,
    apply_ssgi_cascade_recipe,
    apply_cmp_normal_mips_recipe,
    apply_cmp_update_reflection_recipe,
)


REGISTRY = {
    recipe.__name__.removeprefix("apply_").removesuffix("_recipe"): recipe
    for recipe in _SPECIALIZED
}
REGISTRY.update((recipe.name, recipe) for recipe in FIXED_PASSES)
RECIPES = tuple(REGISTRY.values())


def apply_recipes(staging, records, blobs, compiler):
    applied = []
    for recipe in RECIPES:
        result = recipe(staging, records, blobs, compiler)
        if result:
            applied.append(result)
    return applied
