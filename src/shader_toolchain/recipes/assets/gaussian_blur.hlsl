// SM_BINDINGS_BEGIN
#include "post_fxaa_abi.hlsl"

SamplerState PointClampClamp : register(s1);
Texture2D<float4> inputColor : register(t0);
// SM_BINDINGS_END

static const float BLUR_WEIGHTS[11] =
{
    0.012224470265209675,
    0.027834679931402206,
    0.06559061259031296,
    0.12097757309675217,
    0.17466631531715393,
    0.1974126547574997,
    0.17466631531715393,
    0.12097757309675217,
    0.06559061259031296,
    0.027834679931402206,
    0.012224470265209675,
};

// The blur pass offsets pixel positions before normalization. The
// downsample pass receives UVs and scales only the tap displacement.
float3 GaussianBlur(float2 center, bool vertical, bool inPixels)
{
    float3 color = 0.0;
    for (int tap = 0; tap < 11; ++tap)
    {
        float2 offset = vertical ? float2(0, tap - 5) : float2(tap - 5, 0);
        float2 uv = inPixels
            ? (center + offset) * cb_vContainerPixelSize
            : center + offset * cb_vContainerPixelSize;
        color += inputColor.Sample(PointClampClamp, uv).rgb * BLUR_WEIGHTS[tap];
    }
    return color;
}
