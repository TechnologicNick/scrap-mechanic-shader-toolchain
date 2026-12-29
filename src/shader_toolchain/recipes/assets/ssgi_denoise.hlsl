#if PS_SSS_COUNT == 1
typedef float Subsurface;
#elif PS_SSS_COUNT == 2
typedef float2 Subsurface;
#elif PS_SSS_COUNT == 3
typedef float3 Subsurface;
#elif PS_SSS_COUNT == 4
typedef float4 Subsurface;
#endif

float ViewDepth(float encodedDepth)
{
    float squaredDepth = encodedDepth * encodedDepth;
    return mad(squaredDepth, 499.9, 0.1);
}

bool AcceptNeighborhood(float2 scaledUv, float2 offset, float2 stepSize,
                        float centerDepth, float thresholdSquared)
{
    float4 depths = tAoDepth.Gather(
        LinearClampClamp_s, scaledUv + offset * stepSize);
    depths = depths * depths;
    depths = mad(depths, 499.9, 0.1) - centerDepth;
    float4 accepted = float4(depths * depths < thresholdSquared);
    return dot(accepted, 1.0) == 4.0;
}

struct DenoiseOutput
{
    float4 indirect : SV_Target0;
#if PS_SSS_COUNT
    Subsurface subsurface : SV_Target1;
#endif
};

DenoiseOutput mainPS(
    float4 position : SV_Position0,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0)
{
    DenoiseOutput output;
    float2 scaledUv = cb_settings.vRenderScale * unscaledUv;
    float centerDepth = ViewDepth(
        tAoDepth.SampleLevel(PointClampClamp_s, scaledUv, 0.0));
    if (centerDepth >= cb_vNearFarViewCorner.y - 1.0)
    {
        output.indirect = float4(0.0, 0.0, 0.0, 1.0);
#if PS_SSS_COUNT
        output.subsurface = (Subsurface)0.0;
#endif
        return output;
    }

    float material = tMaterial.SampleLevel(PointClampClamp_s, scaledUv, 0.0);
    float shapedMaterial = 1.0 - pow(abs(1.0 - material), 0.75);
    float edgeMix = saturate(3.6 * shapedMaterial * material);
    edgeMix = min(1.0, max(0.0, edgeMix - 0.15) * 1.42857146);
    edgeMix = 1.0 - edgeMix;
    edgeMix *= edgeMix;
    float neighborWeight = edgeMix * edgeMix;
    float centerWeight = max(0.0001, 1.0 - neighborWeight);

    float4 center = tIndirect.SampleLevel(PointClampClamp_s, uv, 0.0);
    float3 indirectSum = center.rgb * centerWeight;
    float weightSum = centerWeight;
    float aoSum = center.a;
    float sampleCount = 1.0;
#if PS_SSS_COUNT
    Subsurface subsurfaceSum = tSSS.SampleLevel(
        PointClampClamp_s, min(cb_settings.vUvLimit, uv), 0.0);
#endif

    float2 stepSize = cb_vContainerPixelSize * (neighborWeight + 0.25);
    float threshold = min(
        0.5, max(0.01, cb_settings.fThresholdBase
            * centerDepth * centerDepth));
    float thresholdSquared = threshold * threshold;
    static const float2 offsets[8] = {
        float2(-1.0, -1.0), float2( 0.0, -1.0),
        float2( 1.0, -1.0), float2(-1.0,  0.0),
        float2( 1.0,  0.0), float2(-1.0,  1.0),
        float2( 0.0,  1.0), float2( 1.0,  1.0),
    };

    [unroll] for (uint index = 0; index < 8; ++index)
    {
        float2 offset = offsets[index];
        if (AcceptNeighborhood(
                scaledUv, offset, stepSize, centerDepth, thresholdSquared))
        {
            float2 sampleUv = min(cb_settings.vUvLimit, uv + offset * stepSize);
            float4 neighbor = tIndirect.SampleLevel(
                LinearClampClamp_s, sampleUv, 0.0);
            indirectSum += neighbor.rgb * neighborWeight;
            weightSum += neighborWeight;
            aoSum += neighbor.a;
            sampleCount += 1.0;
#if PS_SSS_COUNT
            subsurfaceSum += tSSS.SampleLevel(
                LinearClampClamp_s, sampleUv, 0.0);
#endif
        }
    }

    output.indirect = float4(
        indirectSum / weightSum, aoSum / sampleCount);
#if PS_SSS_COUNT
    output.subsurface = subsurfaceSum / sampleCount;
#endif
    return output;
}
