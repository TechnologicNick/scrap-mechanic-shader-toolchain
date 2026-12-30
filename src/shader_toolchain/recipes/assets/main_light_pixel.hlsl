// The maximum channel is clamped before adding the independent additive
// lights. Albedo alpha carries glow, which bypasses lighting at full strength.
float3 mainPS(float4 position : SV_Position, float2 uv : UNSCALED_UV0) : SV_Target0
{
    DeferredSurface surface = ReadDeferredSurface(uv);
    LightAccumulation lights = (LightAccumulation)0;
#if PS_CAMERA_LIGHT
    lights.maximum = CameraLight(surface);
#endif
#if PS_DIRECTIONAL_LIGHT
    lights.maximum = max(DirectionalLight(surface), lights.maximum);
#endif
    if (surface.linearDepth < cb_cluster.fClusterMaxFarLights)
    {
        MaterialCluster cluster = FindClusterByUv(uv, surface.linearDepth);
        AmbientLights(cluster, surface, lights);
        lights.additive = PointLights(cluster, surface, lights.maximum);
        SpotLights(cluster, surface, lights);
    }
    float3 lighting = saturate(lights.maximum) + lights.additive;
#if PS_HORIZON_LIGHT
    lighting = AddHorizonLight(surface, lighting);
#endif
    return lerp(lighting, surface.albedo.rgb, surface.albedo.a);
}
