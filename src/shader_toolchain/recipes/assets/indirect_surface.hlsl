struct IndirectSurface
{
    float2 screenUv;
    float2 uv;
    float depth;
#if SM_INDIRECT_AO || PS_REFLECTION
    float3 position;
    float3 view;
#endif
    float3 normal;
#if SM_INDIRECT_AO || PS_SSS_COUNT || PS_SSGI || PS_ULTRA
    float noise;
    uint mip;
#endif
#if SM_INDIRECT_CLUSTER
    MaterialCluster cluster;
#endif
};

float ReadAoDepth(float2 uv, float mip)
{
    float value = tAoDepth.SampleLevel(LinearClampClamp_s, uv, mip);
    return value * value * 499.9 + 0.1;
}

// A large jump across the depth quad forces sampling at full resolution.
uint SelectAoMip(float2 uv, float depth)
{
    float4 values = tAoDepth.Gather(LinearClampClamp_s, uv, int2(4, 4)).zwyx;
    float4 z = values * values * 499.9 + 0.1;
    float4 edges = z.wzwy - z;
    float2 largest = max(abs(edges.xz), abs(edges.yw));
    float jump = max(largest.x, largest.y) / max(0.00025, depth * 0.001);
    float flatness = min(1.0, jump) * -2.0 + 2.0;
    return min(2u, (uint)ceil((cb_f720To4K + cb_f720To4K) * flatness));
}

IndirectSurface ReadIndirectSurface(float2 screenUv, float2 uv, uint2 pixel, float depth)
{
    IndirectSurface surface;
    surface.screenUv = screenUv;
    surface.uv = uv;
    surface.depth = depth;
#if SM_INDIRECT_AO || PS_REFLECTION
    surface.position = ReconstructViewPosition(screenUv, depth);
    surface.view = normalize(surface.position);
#endif
    surface.normal = DecodeOctNormal(tNormal.Load(int3(pixel, 0)));
#if SM_INDIRECT_AO || PS_SSS_COUNT || PS_SSGI || PS_ULTRA
    uint2 noisePixel = uint2(float2(uint2(cb_vTargetSize)) * screenUv) & 63u;
    float noise = tScreenNoise.Load(int3(noisePixel, 0));
    surface.noise = frac(cb_fTime * 0.1 + noise) - 0.5;
    surface.mip = SelectAoMip(uv, depth);
#endif
#if SM_INDIRECT_CLUSTER
    surface.cluster = FindClusterByUv(screenUv, depth);
#endif
    return surface;
}
