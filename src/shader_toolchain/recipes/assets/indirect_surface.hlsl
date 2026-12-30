struct IndirectSurface
{
    float2 screenUv;
    float2 uv;
    float depth;
    float3 normal;
#if SM_INDIRECT_AO || PS_REFLECTION
    float3 position;
    float3 view;
#endif
#if PS_REFLECTION
    float distance;
    float3 world;
    float3 worldNormal;
    float3 reflected;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT || SM_SCREEN_GI
    float depthFade;
    float fadeSquared;
    float noise;
    float jitter;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT
    uint mip;
#endif
#if PS_SSS_COUNT
    float visibility;
    bool clutter;
#endif
#if SM_SCREEN_GI
    float spatialNoise;
    float facing;
#endif
#if SM_INDIRECT_CLUSTER
    MaterialCluster cluster;
#endif
};

#if PS_REFLECTION
struct IndirectMaterial
{
    float4 diffuse;
    float specular;
    float roughness;
    float matte;
    uint tag;
    bool metal;
    bool terrain;
    bool lit;
};
#endif

// Read position on a downsampled grid. The depth texture is sampled on its
// own pixel grid, while the view plane uses the unscaled pixel coordinates.
float2 SnapToDepthGrid(float2 uv, float2 size)
{
    return float2(uint2(uv * size)) / size;
}

float3 DepthGridPosition(float2 unscaled, float depth)
{
    float2 plane = (float2(unscaled.x, 1.0 - unscaled.y) * 2.0 - 1.0) * cb_vNearFarViewCorner.zw;
    return float3(plane * depth, -depth);
}

float ReadAoDepth(float2 uv, float mip)
{
#if PS_ULTRA
    float value = tAoDepth.SampleLevel(PointClampClamp, uv, mip);
#else
    float value = tAoDepth.SampleLevel(LinearClampClamp, uv, mip);
#endif
    return DecodeAoDepth(value);
}

// A large jump across the depth quad forces sampling at full resolution.
float RelativeDepthJump(float2 uv, float depth)
{
    float4 values = tAoDepth.Gather(LinearClampClamp, uv, int2(4, 4)).zwyx;
    float4 z = DecodeAoDepthQuad(values);
    float4 edges = abs(z.wzwy - z);
    float2 largest = max(edges.xz, edges.yw);
    float jump = max(largest.x, largest.y) / max(0.00025, depth * 0.001);
    return min(1.0, jump);
}

uint SelectAoMip(float2 uv, float depth)
{
    float jump = RelativeDepthJump(uv, depth);
    float scale = cb_f720To4K + cb_f720To4K;
    return min(2u, (uint)ceil(scale * (jump * -2.0 + 2.0)));
}

IndirectSurface ReadIndirectSurface(float2 screenUv, float2 uv, uint2 pixel, float depth)
{
    IndirectSurface surface = (IndirectSurface)0;
    surface.screenUv = screenUv;
    surface.uv = uv;
    surface.depth = depth;
#if SM_INDIRECT_AO || PS_SSS_COUNT || SM_SCREEN_GI
    uint2 noisePixel = uint2(float2(uint2(cb_vTargetSize)) * screenUv);
#endif
#if SM_INDIRECT_AO || PS_REFLECTION
#if ORTHO
    // Offset the view-plane position after constructing it. This keeps
    // the half-resolution pass's translation separate from the grid math.
    surface.position = float3(ViewPlane(screenUv), -depth);
    surface.position.xy += cb_vViewTranslate;
#else
    surface.position = ReconstructViewPosition(screenUv, depth);
#endif
#endif
#if PS_REFLECTION
    surface.distance = length(surface.position);
    surface.world = mul(viewToWorld, float4(surface.position, 1.0)).xyz;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT || SM_SCREEN_GI
    surface.noise = tScreenNoise.Load(int3(noisePixel & 63u, 0));
#endif
    surface.normal = DecodeOctNormal(tNormal.Load(int3(pixel, 0)));
    return surface;
}
