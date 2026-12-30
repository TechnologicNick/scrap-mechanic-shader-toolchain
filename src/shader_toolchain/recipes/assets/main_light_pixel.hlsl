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
    lights.maximum = max(lights.maximum, DirectionalLight(surface));
#endif
    if (surface.linearDepth < cb_cluster.fClusterMaxFarLights)
    {
        float3 world = surface.worldPosition;
        float3 neighbor = world + ddx_coarse(world) + ddy_coarse(world);
        float fade = 1.0 - saturate((1.0 / 0.15) * surface.cameraRange);
        MaterialCluster cluster = FindClusterByUv(uv, surface.linearDepth);
        AmbientLights(cluster, surface, fade, lights);
        lights.additive = PointLights(cluster, surface, lights.maximum);
        SpotLights(cluster, surface, neighbor, lights);
    }
    float3 lighting = saturate(lights.maximum) + lights.additive;
#if PS_HORIZON_LIGHT
    lighting = AddHorizonLight(surface, lighting);
#endif
    return lerp(lighting, surface.albedo.rgb, surface.albedo.a);
}
