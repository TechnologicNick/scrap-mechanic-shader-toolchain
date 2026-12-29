float4 ReadUpsample(Texture2D<float4> image, float2 uv)
{
    return image.SampleLevel(LinearClampClamp, min(cb_vUvLimitMipDown, uv), 0.0);
}

// A cross at twice the radius of the four diagonal taps.
// Each diagonal contributes twice as much as an axial sample.
float4 UpsampleEight(Texture2D<float4> image, float2 uv, float2 offset)
{
    float4 nw = ReadUpsample(image, uv - offset);
    float4 ne = ReadUpsample(image, uv + float2(offset.x, -offset.y));
    float4 sw = ReadUpsample(image, uv + float2(-offset.x, offset.y));
    float4 se = ReadUpsample(image, uv + offset);

    float4 sum = 2.0 * nw + 2.0 * ne;
    sum += 2.0 * sw;
    sum += 2.0 * se;
    sum += ReadUpsample(image, uv + float2(0, 2.0 * offset.y));
    sum += ReadUpsample(image, uv + float2(0, -2.0 * offset.y));
    sum += ReadUpsample(image, uv + float2(-2.0 * offset.x, 0));
    sum += ReadUpsample(image, uv + float2(2.0 * offset.x, 0));
    return sum;
}
