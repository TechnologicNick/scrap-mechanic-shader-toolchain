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

float ProbeLodFromRoughness(float roughness)
{
    return 5.0 * (1.0 / rsqrt(max(0.01, roughness)));
}

float ProbeLod(float gloss)
{
    return ProbeLodFromRoughness(1.0 - gloss);
}

// Cube-face renders store the square root of the normalized distance in
// alpha. The first representable distance is 0.5 and the last is 128.
float EncodeProbeDepth(float distance)
{
    return sqrt((distance - 0.5) * (1.0 / 127.5));
}

float DecodeProbeDepth(float alpha)
{
    return alpha * alpha * 127.5 + 0.5;
}
