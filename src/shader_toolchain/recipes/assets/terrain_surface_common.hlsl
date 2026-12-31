struct PaintedLayers
{
    float3 weight;
    uint3 index;
};

void OrderByLayer(inout float2 weight, inout uint2 index)
{
    if (index.y < index.x)
    {
        weight = weight.yx;
        index = index.yx;
    }
}

// Select the strongest three of eight paint weights. Composite in layer
// order so changing the relative weights never swaps which material is on top.
void SelectPaintedLayers(TerrainSurface input, out PaintedLayers layers)
{
#if SM_EDITOR_TERRAIN_SURFACE
    float4 a = tMatA.Sample(LinearClampClamp, input.weightUv);
    float4 b = tMatB.Sample(LinearClampClamp, input.weightUv);
#else
    float3 uv = float3(input.weightUv, input.tile);
    float4 a = taMatA.Sample(LinearClampClamp, uv);
    float4 b = taMatB.Sample(LinearClampClamp, uv);
#endif
    float weights[8];
    [unroll]
    for (uint channel = 0; channel < 4; ++channel)
    {
        weights[channel] = a[channel];
        weights[channel + 4] = b[channel];
    }

    layers = (PaintedLayers)0;
    // The strict comparison breaks ties in favor of the lower layer.
    uint selected = 0;
    [unroll]
    for (uint rank = 0; rank < 3; ++rank)
    {
        [unroll]
        for (uint i = 0; i < 8; ++i)
        {
            if (layers.weight[rank] < weights[i])
            {
                layers.weight[rank] = weights[i];
                layers.index[rank] = i;
                selected = i;
            }
        }
        // With no positive weight left, this clears an already empty slot.
        weights[selected] = 0;
    }
    OrderByLayer(layers.weight.xy, layers.index.xy);
    OrderByLayer(layers.weight.xz, layers.index.xz);
    OrderByLayer(layers.weight.yz, layers.index.yz);
}
