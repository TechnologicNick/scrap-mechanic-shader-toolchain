#if VS_WIND_BASE
#if VS_PUSH || VS_PUSH_PER_VERTEX
// The push map stores a signed XY bend and a height in the local volume.
// The rigid path rotates around the instance origin. Soft leaves can then
// sample the volume again and reduce their wind response on contact.
float3 PushAsset(float3 world, float3 origin, float3 normal, inout float2 weights, bool perVertex)
{
    float3 anchor = perVertex ? world : float3(origin.xy, origin.z + 0.5);
    float2 uv = (anchor.xy - cb_vPushMapPos) * cb_vPushMapScale;
    float windResponse = 1.0;
    if (all(uv >= 0.01) && all(uv <= 0.99))
    {
        uint2 cell = uint2(uv * cb_uPushMapSize);
        float3 push = tPushMap.Load(int3(cell, 0));
        float height = push.z * cb_fPushMapDepth + cb_fPushMapZ;
        float delta = anchor.z - (1.0 + height);
        float flexibility = min(1.0, 100.0 * weights.x);
        float influence = 1.0 - min(1.0, abs(delta));
        float2 bend = push.xy * 2.0 - 1.0;
        if (perVertex)
        {
            influence *= flexibility;
            influence *= dot(abs(bend), 1.0);
            windResponse = 1.0 - saturate(100.0 * influence);
            bend *= influence;
            float lift = clamp(delta, -1.0, 1.0) * length(bend);
            world += cross(-float3(bend, lift), normal);
        }
        else
        {
            float2 angle = (bend.yx * influence) * float2(-0.314159265, 0.314159265);
            float sinX, cosX, sinY, cosY;
            sincos(angle.y, sinY, cosY);
            sincos(angle.x, sinX, cosX);
            float3 local = world - origin;
            float3 rotated;
            rotated.x = dot(local, float3(cosY, sinY * sinX, sinY * -cosX));
            rotated.y = dot(local.yz, float2(cosX, sinX));
            rotated.z = dot(local, float3(sinY, cosY * -sinX, cosY * cosX));
            world = rotated + origin;
        }
    }
    weights *= windResponse;
    return world;
}
#endif

float3 BendAsset(float3 world, float3 origin, float3 normal, float tilt, float2 weights)
{
#if VS_PUSH
    world = PushAsset(world, origin, normal, weights, false);
#endif
    float range = saturate((length(world - cb_vMainCameraWorldPosition) - 20.0) * 0.005);
    float2 wind = -cb_vWind * (cb_fTime - weights.y * tilt);
#if VS_PUSH_PER_VERTEX
    world = PushAsset(world, origin, normal, weights, true);
#endif
#if VS_WIND_SOFT
    // Fine ripples follow the vertex, while the two slower frequencies
    // below move the whole instance coherently.
    float flutter = 130.0 * SimplexKernel(world.xy * 2.021 + wind * 1.25);
    float gust = SimplexKernel(world.xy * 2.011 + wind * 0.25);
    float amplitude = (flutter * gust) * 650.0;
    float stiffness = range * 0.2 + weights.x;
    world += (normal * amplitude) * stiffness;
    world.z -= amplitude * stiffness;
#endif
    float2 scroll = wind * 0.55;
    float2 sway;
    sway.x = SimplexKernel(origin.xy * 0.12 + scroll);
    sway.y = SimplexKernel(origin.xy * 0.06 + scroll);
    float2 offset = (tilt * sway) * weights.y * 130.0;
    world.xy += offset * (range * 22.0 + 10.0);
    return world;
}
#endif
