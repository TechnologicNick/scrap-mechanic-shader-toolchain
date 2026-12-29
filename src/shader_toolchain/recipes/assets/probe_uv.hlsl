float2 ProbeUv(float3 direction)
{
    float l1 = abs(direction.x) + abs(direction.y) + abs(direction.z);
    float2 uv = direction.xy * rcp(max(0.0001, l1));
    float2 folded = 1.0 - abs(uv.yx);
    folded = uv < 0.0 ? -folded : folded;
    uv = direction.z <= 0.0 ? folded : uv;

    // Reflection probes use the mirrored tile two cells from the origin.
    uv += float2(-2, 2);
    uv = max(abs(uv.x), abs(uv.y)) >= 1.0 ? -uv : uv;
    return uv * 0.5 + 0.5;
}

float ProbeLod(float gloss)
{
    float roughness = max(0.01, 1.0 - gloss);
    return 5.0 * (1.0 / rsqrt(roughness));
}
