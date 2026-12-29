void mainPS(float4 position : SV_Position0, float2 uv : UV0, float2 screenUv : UNSCALED_UV0
#if PS_CASCADE || PS_AO
          , out float2 outOcclusion : SV_Target0
#endif
#if PS_INDIRECT
          , out float3 outIndirect : SV_Target1
#endif
#if PS_SSS
          , out float4 outSss : SV_Target2
#endif
)
{
    uint2 pixel = uint2(float2(cb_vuViewportSize) * screenUv);
    float depth = tHzb.Load(int3(pixel, 0));
    if (depth >= cb_vNearFarViewCorner.y - 1.0)
    {
#if PS_CASCADE || PS_AO
        outOcclusion = 1.0;
#endif
#if PS_INDIRECT
        outIndirect = 0.0;
#endif
#if PS_SSS
        outSss = 1.0;
#endif
        return;
    }

#if PS_AO || PS_SSS || PS_INDIRECT || PS_CASCADE
    UpscaledLight light = UpscaleLighting(pixel, screenUv, uv, depth);
#endif
#if PS_CASCADE || PS_AO
    outOcclusion = float2(light.indirectAo.w, light.cascade);
#endif
#if PS_INDIRECT
    outIndirect = light.indirectAo.xyz;
#endif
#if PS_SSS
    outSss = light.sss;
#endif
}
