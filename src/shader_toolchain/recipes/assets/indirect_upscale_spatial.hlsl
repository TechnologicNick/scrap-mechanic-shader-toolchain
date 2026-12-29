#if SM_UPSCALE_FILTER
struct Footprint
{
    float depth;
    float variance;
    float exponent;
    float edge;
};

struct WeightedLight
{
    float weight;
    float4 indirectAo;
    float4 sss;
};

float MaterialEdge(float2 material)
{
    float response = 1.0 - pow(abs(1.0 - material.y), 0.75);
    float edge = saturate((material.x * response) * 3.6);
    return min(1.0, max(0.0, edge - 0.15) * (1.0 / 0.7));
}

uint CrossRadius(float depth, float edge)
{
    bool highResolution = cb_f720To4K > 0.0;
    uint period = uint(edge * -2.0 + 3.0);
    float phase = float(cb_uFrameCount % period);
    float jitter = phase * (1.0 - saturate(depth * 0.25)) * cb_fFrameRateScale;
    uint stride = uint(jitter * float(highResolution) + (highResolution ? 2.0 : 1.0));
    float flatness = (1.0 - edge) * (1.0 - edge);
    float scale = (flatness * flatness * cb_f720To4K) * 4.0 + 1.0;
    return uint(stride * scale);
}

// Keep two sums. A tap enters the primary sum only if all four depths agree.
// When the cross straddles an edge, partial coverage provides a fallback.
void AccumulateTap(int2 pixel, float bias, Footprint filter,
                   inout WeightedLight primary, inout WeightedLight fallback)
{
    if (all(float2(pixel) < cb_vTargetSize) && all(pixel > 0))
    {
        float2 halfPixel = (cb_vContainerPixelSize * cb_vRenderScale) * 0.5;
        float2 uv = (float2(pixel) / cb_vTargetSize) * cb_vRenderScale + halfPixel;
        float4 encoded = tAoDepth.Gather(LinearClampClamp_s, uv);
        float4 delta = (encoded * encoded) * 499.9 + 0.1 - filter.depth;
        float4 error = delta * delta;
        float count = dot(float4(error < filter.variance), 1.0);
        float2 sourceUv = min(uv * cb_settings.vInvScale, cb_settings.vUvLimit);
#if PS_INDIRECT || PS_AO
        float4 indirectAo = tIndirect_Ao.SampleLevel(LinearClampClamp_s, sourceUv, 0);
#endif
#if PS_SSS
        float4 sss = tSSS.SampleLevel(LinearClampClamp_s, sourceUv, 0);
#endif
        if (count <= 3.0)
        {
            float weight = count * 0.25 + 0.01;
            fallback.weight += weight;
#if PS_INDIRECT || PS_AO
            fallback.indirectAo += indirectAo * weight;
#endif
#if PS_SSS
            fallback.sss += sss * weight;
#endif
        }
        else
        {
            float gaussian = exp(-dot(error, 0.25) * rcp(filter.variance));
            float adjusted = lerp(gaussian, bias, filter.edge);
            float4 overlap = max(0.0, 1.0 - error / filter.variance);
            float coverage = pow(dot(overlap, 0.25), filter.exponent);
            float weight = adjusted * coverage;
            primary.weight += weight;
#if PS_INDIRECT || PS_AO
            primary.indirectAo += indirectAo * weight;
#endif
#if PS_SSS
            primary.sss += sss * weight;
#endif
        }
    }
}

void FilterCross(uint2 pixel, float depth, inout UpscaledLight result)
{
    Footprint filter;
    filter.depth = depth;
    filter.edge = MaterialEdge(tMaterial.Load(int3(pixel, 0)).xy);
    float threshold = clamp((depth * depth) * (cb_f720To4K * -0.02 + 0.03), 0.01, 0.5);
    filter.variance = threshold * threshold;
    filter.exponent = cb_f720To4K * 8.0 + 4.0;
    int radius = int(CrossRadius(depth, filter.edge));
    int2 center = int2(pixel);
    WeightedLight primary = (WeightedLight)0;
    WeightedLight fallback = (WeightedLight)0;
    AccumulateTap(center + int2( 0, -1) * radius, 0.125, filter, primary, fallback);
    AccumulateTap(center + int2(-1,  0) * radius, 0.125, filter, primary, fallback);
    AccumulateTap(center,                         0.5,   filter, primary, fallback);
    AccumulateTap(center + int2( 1,  0) * radius, 0.125, filter, primary, fallback);
    AccumulateTap(center + int2( 0,  1) * radius, 0.125, filter, primary, fallback);

    result.edge = filter.edge;
#if PS_INDIRECT || PS_AO
    float4 ambient = float4(((1.0 - filter.edge) * 0.125).xxx, 1.0);
    float4 partial = fallback.weight > filter.edge * 0.04
        ? fallback.indirectAo / fallback.weight : ambient;
    result.indirectAo = primary.weight > 0.0 ? primary.indirectAo / primary.weight : partial;
#endif
#if PS_SSS
    float4 partialSss = fallback.weight > 0.0 ? fallback.sss / fallback.weight : 0.0;
    result.sss = primary.weight > 0.0 ? primary.sss / primary.weight : partialSss;
#endif
}
#endif
