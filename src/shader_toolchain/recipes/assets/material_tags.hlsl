// G-buffer material alpha is an eight-bit UNORM tag. The low three bits
// choose the lighting model. The upper five select a per-frame profile.
// In a blended G-buffer write, alpha carries coverage until blending.
static const uint MODEL_DEFAULT = 0u;
static const uint MODEL_FOLIAGE = 1u;
static const uint MODEL_CLUTTER = 2u;
static const uint MODEL_SKIN = 3u;
static const uint MODEL_HAIR = 4u;
static const uint MODEL_TRANSLUCENT = 5u;
static const uint MODEL_METAL = 6u;
static const uint MODEL_VOXEL_TERRAIN = 7u;

// The reflection prepass reserves two tags. Lighting tests the normalized
// channel against the water threshold before looking up ordinary probes.
static const float WATER_REFLECTION_TAG = 240.0 / 255.0;
static const float SURFACE_REFLECTION_TAG = 248.0 / 255.0;

static const uint MATERIAL_MODEL_MASK = 7u;
static const uint MATERIAL_PROFILE_MASK = 31u;
static const uint MATERIAL_PROFILE_SHIFT = 3u;

float EncodeMaterialTag(uint model, uint profileIndex)
{
    uint profile = (profileIndex & MATERIAL_PROFILE_MASK) << MATERIAL_PROFILE_SHIFT;
    return float(profile | (model & MATERIAL_MODEL_MASK)) / 255.0;
}

uint DecodeMaterialTag(float encoded)
{
    return uint(encoded * 255.0 + 0.5);
}

uint4 DecodeMaterialQuad(float4 encoded)
{
    return uint4(encoded * 255.0 + 0.5);
}

uint MaterialModel(uint tag)
{
    return tag & MATERIAL_MODEL_MASK;
}

uint MaterialProfileIndex(uint tag)
{
    return (tag >> MATERIAL_PROFILE_SHIFT) & MATERIAL_PROFILE_MASK;
}
