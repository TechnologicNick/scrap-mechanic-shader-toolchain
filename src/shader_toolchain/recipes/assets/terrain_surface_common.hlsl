struct PaintedLayer
{
    float weight;
    uint index;
};

void OrderByLayer(inout PaintedLayer a, inout PaintedLayer b)
{
    if (b.index < a.index)
    {
        PaintedLayer temp = a;
        a = b;
        b = temp;
    }
}

// Select the strongest three of eight paint weights. Composite in layer
// order so changing the relative weights never swaps which material is on top.
void SelectPaintedLayers(TerrainSurface input, out PaintedLayer layers[3])
{
#if SM_EDITOR_TERRAIN_SURFACE
    float4 a = tMatA.Sample(LinearClampClamp_s, input.weightUv);
    float4 b = tMatB.Sample(LinearClampClamp_s, input.weightUv);
#else
    float3 uv = float3(input.weightUv, input.tile);
    float4 a = taMatA.Sample(LinearClampClamp_s, uv);
    float4 b = taMatB.Sample(LinearClampClamp_s, uv);
#endif
    float weights[8] = {a.x, a.y, a.z, a.w, b.x, b.y, b.z, b.w};
    uint selected = 0;
    [unroll]
    for (uint rank = 0; rank < 3; ++rank)
    {
        PaintedLayer winner = {0, 0};
        [unroll]
        for (uint i = 0; i < 8; ++i)
        {
            if (winner.weight < weights[i])
            {
                winner.weight = weights[i];
                winner.index = i;
                selected = i;
            }
        }
        layers[rank] = winner;
        weights[selected] = 0;
    }
    OrderByLayer(layers[0], layers[1]);
    OrderByLayer(layers[0], layers[2]);
    OrderByLayer(layers[1], layers[2]);
}
