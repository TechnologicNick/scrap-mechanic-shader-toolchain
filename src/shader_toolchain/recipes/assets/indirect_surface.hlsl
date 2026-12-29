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
#if SM_SCREEN_GI
    float facing;
    float3 reflected;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT || SM_SCREEN_GI
    float noise;
#if SM_SCREEN_GI
    float spatialNoise;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT
    uint mip;
#endif
#endif
#if SM_INDIRECT_CLUSTER
    MaterialCluster cluster;
#endif
};

// Read position on a downsampled grid. The depth texture is sampled on its
// own pixel grid, while the view plane uses the unscaled pixel coordinates.
float3 DepthGridPosition(float2 uv, float2 size, float depth)
{
    float2 unscaled = float2(uint2(size * (uv * cb_settings.vInvRenderScale))) / size;
    float2 plane = (float2(unscaled.x, 1.0 - unscaled.y) * 2.0 - 1.0) * cb_vNearFarViewCorner.zw;
    return float3(plane * depth, -depth);
}

float ReadAoDepth(float2 uv, float mip)
{
#if PS_ULTRA
    float value = tAoDepth.SampleLevel(PointClampClamp_s, uv, mip);
#else
    float value = tAoDepth.SampleLevel(LinearClampClamp_s, uv, mip);
#endif
    return value * value * 499.9 + 0.1;
}

// A large jump across the depth quad forces sampling at full resolution.
float RelativeDepthJump(float2 uv, float depth)
{
    float4 values = tAoDepth.Gather(LinearClampClamp_s, uv, int2(4, 4)).zwyx;
    float4 z = values * values * 499.9 + 0.1;
    float4 edges = z.wzwy - z;
    float2 largest = max(abs(edges.xz), abs(edges.yw));
    float jump = max(largest.x, largest.y) / max(0.00025, depth * 0.001);
    return min(1.0, jump);
}

uint SelectAoMip(float2 uv, float depth)
{
    float flatness = RelativeDepthJump(uv, depth) * -2.0 + 2.0;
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
#if SM_INDIRECT_AO || PS_SSS_COUNT || SM_SCREEN_GI
    uint2 noisePixel = uint2(float2(uint2(cb_vTargetSize)) * screenUv) & 63u;
    float noise = tScreenNoise.Load(int3(noisePixel, 0));
#if SM_SCREEN_GI
    surface.spatialNoise = noise;
#endif
    surface.noise = frac(cb_fTime * 0.1 + noise) - 0.5;
#if SM_INDIRECT_AO || PS_SSS_COUNT
    surface.mip = SelectAoMip(uv, depth);
#endif
#endif
#if SM_INDIRECT_CLUSTER
    surface.cluster = FindClusterByUv(screenUv, depth);
#endif
#if SM_SCREEN_GI
    surface.facing = dot(surface.normal, -surface.view);
    surface.reflected = reflect(surface.view, surface.normal);
#endif
    return surface;
}
