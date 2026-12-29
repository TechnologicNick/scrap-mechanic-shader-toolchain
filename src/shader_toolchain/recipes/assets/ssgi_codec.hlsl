static const float CASCADE_PACK_SCALE = 65535.0;

// The upper six bits hold fourth-root luminance. Two signed square-root
// chroma channels share the remaining ten bits, orange above green.
float3 DecodeCascadeIndirect(uint packedIndirect)
{
    // SM_COVERAGE_CANARY: packed_decode
    float luminance = float((packedIndirect >> 10) & 63) * (1.0 / 63.0);
    luminance *= luminance;
    luminance = 64.0 * (luminance * luminance);

    float2 chroma = float2(packedIndirect & 31, (packedIndirect >> 5) & 31);
    chroma = chroma * (1.0 / 15.0) - 1.0;
    chroma = abs(chroma) * chroma;
    float green = chroma.x;
    float orange = chroma.y;
    float r = (orange * 2.0 + 1.0) - green * 2.0;
    float g = green * 2.0 + 1.0;
    float b = 1.0 + (-(green * 2.0) - orange * 2.0);
    return max(0.0, float3(r, g, b) * luminance);
}

float EncodeCascadeIndirect(float3 indirect)
{
    // SM_COVERAGE_CANARY: packed_encode
    float orange = indirect.r - indirect.b;
    float redBlueMean = orange * 0.5 + indirect.b;
    float green = indirect.g - redBlueMean;
    float luminance = green * 0.5 + redBlueMean;
    float y = sqrt(sqrt(saturate(luminance * (1.0 / 64.0))));

    float2 chroma = float2(orange, green) * rcp(max(0.01, luminance));
    chroma *= rsqrt(max(0.0001, 4.0 * abs(chroma)));
    uint2 codes = uint2(clamp(chroma * 15.0 + 15.5, 0.0, 30.0));
    uint packed = (codes.x << 5) + uint(y * 63.0 + 0.5) * 1024 + codes.y;
    return float(packed) * (1.0 / CASCADE_PACK_SCALE);
}
