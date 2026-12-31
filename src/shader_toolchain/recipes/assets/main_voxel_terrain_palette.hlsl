#if MAX_MATERIAL_COUNT > 1
#if PS_SHADER_QUALITY_LOW
static const uint layerLimit = 2;
#elif PS_SHADER_QUALITY_MEDIUM
static const uint layerLimit = 3;
#else
static const uint layerLimit = 4;
#endif

// Keep the strongest two, three or four layers in place. Replacing only
// the weakest slot preserves the accumulation order, including ties.
void BlendPalette(TerrainVaryings input, TerrainProjection p, inout TerrainBlend result)
{
    static const uint count = min(MAX_MATERIAL_COUNT, layerLimit);
    int palette[MAX_MATERIAL_COUNT];
    float weights[MAX_MATERIAL_COUNT];
    [unroll]
    for (uint i = 0; i < min(4, MAX_MATERIAL_COUNT); ++i)
    {
        palette[i] = cb_vPaletteToSurface0[i];
        weights[i] = input.weights[i];
    }
#if MAX_MATERIAL_COUNT >= 5
    palette[4] = cb_vPaletteToSurface1.x;
    weights[4] = input.extra.x;
#endif
#if MAX_MATERIAL_COUNT == 6
    palette[5] = cb_vPaletteToSurface1.y;
    weights[5] = input.extra.y;
#endif

    float selected[count];
    uint slots[count];
    [unroll]
    for (uint j = 0; j < count; ++j)
    {
        selected[j] = weights[j];
        slots[j] = j;
    }
    [unroll]
    for (uint candidate = count; candidate < MAX_MATERIAL_COUNT; ++candidate)
    {
        uint weakest = 0;
        [unroll]
        for (uint k = 1; k < count; ++k)
            if (selected[k] < selected[weakest])
                weakest = k;
        if (weights[candidate] > selected[weakest])
        {
            selected[weakest] = weights[candidate];
            slots[weakest] = candidate;
        }
    }

    [unroll]
    for (uint slot = 0; slot < count; ++slot)
    {
        uint id = palette[slots[slot]];
        float amount = selected[slot];
        if (amount > 0.0)
            BlendSurface(id, amount, p, result);
    }
}
#endif
