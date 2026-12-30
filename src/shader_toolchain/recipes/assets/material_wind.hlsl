#if VS_WIND_BASE
#if VS_PUSH
// Rotate the rigid instance around its origin. The contact is measured
// half a unit above the origin. A unit bend tilts that axis by 18 degrees.
float3 TiltAsset(float3 world, float3 origin)
{
    float2 uv = PushMapUv(origin.xy);
    if (InsidePushMap(uv))
    {
        PushContact contact = ReadPushContact(tPushMap, uv, origin.z + 0.5);
        float2 bend = contact.bend * contact.influence;
        float3 local = world - origin;
        float2 angle = bend.yx * float2(-0.314159265, 0.314159265);

        // Compose X then Y for a row vector. Keep the signs on the X factors.
        float sinX, cosX, sinY, cosY;
        sincos(angle.x, sinX, cosX);
        float negSinX = -sinX;
        sincos(angle.y, sinY, cosY);
        float3x3 rotation = float3x3(
            cosY, 0, sinY,
            sinX * sinY, cosX, negSinX * cosY,
            -cosX * sinY, sinX, cosX * cosY);
        float3 rotated = mul(local, rotation);
        world = rotated + origin;
    }
    return world;
}
#endif

#if VS_PUSH_PER_VERTEX
// Soft leaves can also bend at each vertex. Contact damps both wind weights.
float3 PushVertex(float3 world, float3 normal, inout float2 weights)
{
    float2 uv = PushMapUv(world.xy);
    float windResponse = 1.0;
    if (InsidePushMap(uv))
    {
        float flexibility = min(1.0, 100.0 * weights.x);
        PushContact contact = ReadPushContact(tPushMap, uv, world.z);
        float influence = contact.influence * flexibility;
        influence *= dot(abs(contact.bend), 1.0);
        windResponse = 1.0 - saturate(100.0 * influence);
        float2 bend = contact.bend * influence;
        float lift = clamp(contact.heightDelta, -1.0, 1.0) * length(bend);
        world += cross(-float3(bend, lift), normal);
    }
    weights *= windResponse;
    return world;
}
#endif

float3 BendAsset(float3 world, float3x4 placement, float3 objectNormal, float2 weights)
{
    float3 origin = placement._m03_m13_m23;
    float tilt = placement._m21;
#if VS_PUSH
    world = TiltAsset(world, origin);
#endif

    float3 normal = mul((float3x3)placement, objectNormal);
    float distance = length(world - cb_vMainCameraWorldPosition);
    float2 wind = -cb_vWind * (cb_fTime - weights.y * tilt);
    float range = saturate((distance - 20.0) * 0.005);
#if VS_PUSH_PER_VERTEX
    world = PushVertex(world, normal, weights);
#endif
#if VS_WIND_SOFT
    // Fine ripples follow the vertex, while the two slower frequencies
    // below move the whole instance coherently.
    float stiffness = range * 0.2 + weights.x;
    float flutter = 130.0 * SimplexKernel(world.xy * 2.021 + wind * 1.25);
    float gust = SimplexKernel(world.xy * 2.011 + wind * 0.25);
    float amplitude = (flutter * gust) * 650.0;
    world += (normal * amplitude) * stiffness;
    world.z -= amplitude * stiffness;
#endif

    float2 sway;
    sway.x = tilt * SimplexKernel(origin.xy * 0.12 + wind * 0.55);
    sway.y = tilt * SimplexKernel(origin.xy * 0.06 + wind * 0.55);
    float2 offset = sway * weights.y * 130.0;
    world.xy += offset * (range * 22.0 + 10.0);
    return world;
}
#endif
