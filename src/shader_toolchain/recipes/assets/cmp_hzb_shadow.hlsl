// Words 0..7 hold the HDR summary. The remaining records contain a sum
// of mip estimates, a sample count and the maximum distance along each cone.
float2 ShadowUv(float3 world, float4x4 lightClip)
{
    float4 clip = mul(lightClip, float4(world, 1.0));
    return (clip.xy / clip.w) * 0.5 + 0.5;
}

void RecordSpot(uint id, float3 toLight, float3 world, float3 otherWorld)
{
    float2 uv = ShadowUv(world, cb_arrSpot[id].xClip);
    float2 otherUv = ShadowUv(otherWorld, cb_arrSpot[id].xClip);
    float2 delta = (uv - otherUv) * 4096.0;
    float mip = clamp(round(0.5 * log2(dot(delta, delta))), 0.0, 16.0);

    InterlockedAdd(sbFeedback[8 + id * 3], (uint)mip);
    InterlockedAdd(sbFeedback[9 + id * 3], 1);
    float distance = saturate(dot(cb_arrSpot[id].vForward, toLight) * (-1.0 / 256.0));
    InterlockedMax(sbFeedback[10 + id * 3], (uint)(distance * 4294967296.0));
}

void TestSpot(uint id, float3 view, float3 world, float3 otherWorld)
{
    FeedbackSpotLightProps spot = cb_arrSpot[id];
    if (!spot.uEnabled) return;

    float3 toLight = spot.vPosition - view;
    float distance = length(toLight);
    bool inRange = distance * spot.fRcpRange <= 1.0;
    if (!inRange) return;

    float3 direction = toLight / max(0.001, distance);
    float facing = dot(-direction, spot.vForward);
    bool facingLight = facing > 0.0;
    if (!facingLight) return;

    float cone = saturate(facing * spot.fCutoffScale + spot.fCutoffOffset);
    if (cone > 0.0)
        RecordSpot(id, toLight, world, otherWorld);
}

void ShadowFeedback(uint2 pixel, float2 depths)
{
    // Project the upper and lower left depths along the same view ray.
    float2 uv = (float2(pixel) + 0.5) / float2(cb_vuMaxPixel + 1);
    float3 view = ReconstructViewPosition(uv, depths.x);
    float3 otherView = ReconstructViewPosition(uv, depths.y);
    float3 world = mul(viewToWorld, float4(view, 1.0)).xyz;
    float3 otherWorld = mul(viewToWorld, float4(otherView, 1.0)).xyz;

    MaterialCluster cluster = FindClusterByUv(uv, depths.x);
    uint words = cluster.header & 0x00ff0000u;
    while (words)
    {
        uint word = firstbitlow(words);
        uint address = cluster.firstWord + word;
        words ^= 1u << word;
        uint bits = sbVoxelLightIds[address];
        while (bits)
        {
            // The spot masks occupy words 16..23.
            uint bit = firstbitlow(bits);
            uint light = word * 32 + bit;
            bits ^= 1u << bit;
            uint id = light - 512;
            TestSpot(id, view, world, otherWorld);
        }
    }
}
