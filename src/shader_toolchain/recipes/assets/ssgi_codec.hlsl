static const float CASCADE_PACK_SCALE = 65535.0;

// Sky pixels carry zero luminance, neutral chroma (15, 15) and far depth.
static const float2 CASCADE_SKY = float2((15 * 32 + 15) / CASCADE_PACK_SCALE, 1.0);

float EncodeCascadeDepth(float depth, float maxDepth)
{
    return sqrt(saturate((depth - 0.1) / (maxDepth - 0.1)));
}

float4 DecodeCascadeDepthQuad(float4 encoded, float maxDepth)
{
    float4 squared = encoded * encoded;
    return squared * (maxDepth - 0.1) + 0.1;
}

// The upper six bits hold fourth-root luminance. Two signed square-root
// chroma channels share the remaining ten bits, orange above green.
float3 DecodeCascadeIndirect(uint packedIndirect)
{
    // SM_COVERAGE_CANARY: packed_decode
    float luminance = float((packedIndirect >> 10) & 63) * (1.0 / 63.0);
    luminance *= luminance;
    luminance = 64.0 * (luminance * luminance);

    float2 chroma = float2((packedIndirect >> 5) & 31, packedIndirect & 31);
    chroma = chroma * (1.0 / 15.0) - 1.0;
    chroma *= abs(chroma);
    float orange = chroma.x;
    float green = chroma.y;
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

    uint yCode = uint(y * 63.0 + 0.5);
    float2 chroma = float2(orange, green) * rcp(max(0.01, luminance));
    chroma *= rsqrt(max(0.0001, 4.0 * abs(chroma)));
    uint2 codes = uint2(clamp(chroma * 15.0 + 15.5, 0.0, 30.0));
    uint packed = (codes.x << 5) + yCode * 1024 + codes.y;
    return float(packed) * (1.0 / CASCADE_PACK_SCALE);
}

float3 UnpackRadiance(float encoded)
{
    return DecodeCascadeIndirect(uint(encoded * CASCADE_PACK_SCALE + 0.5));
}

struct CascadeQuad
{
    float3 sample0, sample1, sample2, sample3;
};

CascadeQuad DecodeCascadeQuad(uint4 words)
{
    CascadeQuad quad;
    quad.sample0 = DecodeCascadeIndirect(words.x);
    quad.sample1 = DecodeCascadeIndirect(words.y);
    quad.sample2 = DecodeCascadeIndirect(words.z);
    quad.sample3 = DecodeCascadeIndirect(words.w);
    return quad;
}

float3 DecodeCascadeCenterIndirect(float4 encoded)
{
    // The center sums in W, Z, X, Y order. Perimeter taps keep the native
    // Gather order so each color stays paired with its depth weight.
    CascadeQuad quad = DecodeCascadeQuad(uint4(encoded.wzxy * CASCADE_PACK_SCALE + 0.5));
    return quad.sample0 + quad.sample1 + quad.sample2 + quad.sample3;
}
