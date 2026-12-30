#if SM_UPSCALE_FILTER
struct Footprint
{
    float depth;
    float variance;
    float invVariance;
    float exponent;
    float shininess;
    int radius;
};

// Near the camera, cycle the cross through up to three radii. At higher
// resolutions matte surfaces also admit a wider footprint.
uint CrossRadius(float depth, float shininess, float flatness)
{
    bool highResolution = cb_f720To4K > 0.0;
    float enabled = float(highResolution);
    uint period = uint(shininess * -2.0 + 3.0);
    float baseStride = highResolution ? 2.0 : 1.0;
    float nearWeight = 1.0 - saturate(depth * 0.25);
    float phase = float(cb_uFrameCount % period);
    float jitter = nearWeight * phase * cb_fFrameRateScale;
    uint stride = uint(jitter * enabled + baseStride);
    float scale = (flatness * cb_f720To4K) * 4.0 + 1.0;
    return uint(stride * scale);
}

Footprint DepthFootprint(uint2 pixel, float depth)
{
    Footprint filter;
    filter.depth = depth;
    float2 material = tMaterial.Load(int3(pixel, 0)).xy;
    filter.shininess = IndirectShininess(material.x, 1.0 - material.y);
    float matte = 1.0 - filter.shininess;
    float flatness = matte * matte;
    flatness *= flatness;

    float tolerance = cb_f720To4K * -0.02 + 0.03;
    float threshold = clamp((depth * depth) * tolerance, 0.01, 0.5);
    filter.variance = threshold * threshold;
    filter.invVariance = rcp(filter.variance);
    filter.exponent = cb_f720To4K * 8.0 + 4.0;
    filter.radius = int(CrossRadius(depth, filter.shininess, flatness));
    return filter;
}

struct DepthTap
{
    float4 squaredError;
    float matches;
    float weight;
    float2 uv;
};

DepthTap ReadDepthTap(int2 pixel, float bias, Footprint filter)
{
    float2 uv = float2(pixel) / cb_vTargetSize;
    float2 halfPixel = (cb_vContainerPixelSize * cb_vRenderScale) * 0.5;
    uv = uv * cb_vRenderScale + halfPixel;
    float4 encoded = tAoDepth.Gather(LinearClampClamp, uv);
    float4 delta = DecodeAoDepthQuad(encoded) - filter.depth;

    DepthTap tap;
    tap.squaredError = delta * delta;
    float gaussian = exp(-dot(tap.squaredError, 0.25) * filter.invVariance);
    tap.matches = dot(float4(tap.squaredError < filter.variance), 1.0);
    tap.weight = lerp(gaussian, bias, filter.shininess);
    tap.uv = min(uv * cb_settings.vInvScale, cb_settings.vUvLimit);
    return tap;
}

float DepthCoverage(DepthTap tap, Footprint filter)
{
    float4 overlap = max(0.0, 1.0 - tap.squaredError / filter.variance);
    return pow(dot(overlap, 0.25), filter.exponent);
}

// A tap enters the primary sum only if all four depths agree. When the
// cross straddles an edge, partial coverage provides a fallback.
void FilterCross(uint2 coord, float depth, inout UpscaledLight result)
{
    Footprint filter = DepthFootprint(coord, depth);
    int2 center = int2(coord);
    float primaryWeight = 0.0;
    float fallbackWeight = 0.0;
    float4 primaryLight = 0.0;
    float4 fallbackLight = 0.0;
    float4 primaryShadows = 0.0;
    float4 fallbackShadows = 0.0;

    static const int2 offsets[5] = {
        int2(0, -1), int2(-1, 0), int2(0, 0), int2(1, 0), int2(0, 1)
    };
    [unroll] for (uint i = 0; i < 5; ++i)
    {
        float bias = i == 2 ? 0.5 : 0.125;
        int2 pixel = center + offsets[i] * filter.radius;
        if (all(float2(pixel) < cb_vTargetSize) && all(pixel > 0))
        {
            DepthTap tap = ReadDepthTap(pixel, bias, filter);
#if PS_INDIRECT || PS_AO
            float4 indirectAo = tIndirect_Ao.SampleLevel(LinearClampClamp, tap.uv, 0);
#endif
#if PS_SSS
            float4 shadows = tSSS.SampleLevel(LinearClampClamp, tap.uv, 0);
#endif
            if (tap.matches <= 3.0)
            {
                float weight = tap.matches * 0.25 + 0.01;
                fallbackWeight += weight;
#if PS_INDIRECT || PS_AO
                fallbackLight += indirectAo * weight;
#endif
#if PS_SSS
                fallbackShadows += shadows * weight;
#endif
            }
            else
            {
                float weight = tap.weight * DepthCoverage(tap, filter);
#if PS_INDIRECT || PS_AO
                primaryLight += indirectAo * weight;
#endif
                primaryWeight += weight;
#if PS_SSS
                primaryShadows += shadows * weight;
#endif
            }
        }
    }

    result.shininess = filter.shininess;
#if PS_INDIRECT || PS_AO
    float4 ambient = float4(((1.0 - filter.shininess) * 0.125).xxx, 1.0);
    result.indirectAo = primaryWeight > 0.0 ? primaryLight / primaryWeight
        : fallbackWeight > filter.shininess * 0.04 ? fallbackLight / fallbackWeight
        : ambient;
#endif
#if PS_SSS
    result.shadows = primaryWeight > 0.0 ? primaryShadows / primaryWeight
        : fallbackWeight > 0.0 ? fallbackShadows / fallbackWeight
        : 0.0;
#endif
}
#endif
