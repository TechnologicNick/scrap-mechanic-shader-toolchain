// Cross octant boundaries over a triangle and vary the weight ranking
// independently of the material palette. Include the 100-unit parallax cutoff.
cbuffer Fixture : register(b3) { float4 probe; }

TerrainVaryings harnessVS(uint vertexId : SV_VertexID)
{
    float2 ndc = vertexId == 0 ? float2(-1, -1) :
                 vertexId == 1 ? float2(3, -1) : float2(-1, 3);
    float2 uv = ndc * 0.5 + 0.5;
    float depth = probe.w < 0.15 ? 110.0 : 1.0 + probe.z * 24.0;
    float3 normal = (probe.yzw - 0.5) * 2.0;
    normal.xy += 0.85 * ndc;
    TerrainVaryings output;
    output.position = float4(ndc, 0.5, 1);
    output.normal = normal;
    output.world = float3(ndc * 3.0 - probe.yz, probe.w * 2.0 - 1.0);
    output.view = float3(ndc * 2.0, -depth);
    output.edge = probe.y * 0.3 + uv.y * 0.7;
#if MAX_MATERIAL_COUNT == 1
    output.surface = int(probe.z * 60.0);
#else
    float weights[MAX_MATERIAL_COUNT];
    float sum = 0;
    [unroll]
    for (uint i = 0; i < MAX_MATERIAL_COUNT; ++i)
    {
        float value = frac(probe.z + float(i) * probe.w + float(vertexId) * probe.y);
        weights[i] = max(0.0, value - 0.17);
        sum += weights[i];
    }
    weights[0] += 0.02;
    sum += 0.02;
    [unroll]
    for (uint slot = 0; slot < min(MAX_MATERIAL_COUNT, 4); ++slot)
        output.weights[slot] = weights[slot] / sum;
#if MAX_MATERIAL_COUNT >= 5
    output.extra.x = weights[4] / sum;
#endif
#if MAX_MATERIAL_COUNT == 6
    output.extra.y = weights[5] / sum;
#endif
#endif
    return output;
}
