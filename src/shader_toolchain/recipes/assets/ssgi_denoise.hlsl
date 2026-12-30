// A filtered tap is safe only when all four texels in its footprint agree in depth.
bool AcceptNeighborhood(float2 scaledUv, float2 offset, float2 stepSize,
                        float centerDepth, float thresholdSquared)
{
    float4 depths = tAoDepth.Gather(
        LinearClampClamp, scaledUv + offset * stepSize);
    depths = DecodeAoDepthQuad(depths) - centerDepth;
    float4 accepted = float4(depths * depths < thresholdSquared);
    return dot(accepted, 1.0) == 4.0;
}

struct DenoiseOutput
{
    float4 indirect : SV_Target0;
#if PS_SSS_COUNT
    ScreenShadows shadows : SV_Target1;
#endif
};

DenoiseOutput mainPS(
    float4 position : SV_Position0,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0)
{
    DenoiseOutput output;
    float2 scaledUv = unscaledUv * cb_settings.vRenderScale;
    float centerDepth = DecodeAoDepth(
        tAoDepth.SampleLevel(PointClampClamp, scaledUv, 0.0));
    if (centerDepth >= cb_vNearFarViewCorner.y - 1.0)
    {
        output.indirect = float4(0.0, 0.0, 0.0, 1.0);
#if PS_SSS_COUNT
        output.shadows = (ScreenShadows)0.0;
#endif
        return output;
    }

    float material = tMaterial.SampleLevel(PointClampClamp, scaledUv, 0.0);
    float edgeMix = 1.0 - IndirectShininess(material, 1.0 - material);
    edgeMix *= edgeMix;
    float neighborWeight = edgeMix * edgeMix;

    float4 center = tIndirect.SampleLevel(PointClampClamp, uv, 0.0);
    float sampleCount = 1.0;
#if PS_SSS_COUNT
    ScreenShadows shadowSum = tSSS.SampleLevel(
        PointClampClamp, min(cb_settings.vUvLimit, uv), 0.0);
#endif

    // Average occlusion and shadows over all accepted taps. Only the color
    // uses material-dependent weights.
    float aoSum = center.a;
    float centerWeight = max(0.0001, 1.0 - neighborWeight);
    float3 indirectSum = center.rgb * centerWeight;
    float weightSum = centerWeight;

    float2 stepSize = cb_vContainerPixelSize * (neighborWeight + 0.25);
    float threshold = DepthTolerance(centerDepth, cb_settings.fThresholdBase);
    float thresholdSquared = threshold * threshold;

    [unroll] for (uint index = 0; index < 8; ++index)
    {
        float2 offset = NEIGHBOR_OFFSETS[index];
        if (AcceptNeighborhood(
                scaledUv, offset, stepSize, centerDepth, thresholdSquared))
        {
            float2 sampleUv = min(cb_settings.vUvLimit, uv + offset * stepSize);
            float4 neighbor = tIndirect.SampleLevel(
                LinearClampClamp, sampleUv, 0.0);
#if PS_SSS_COUNT
            shadowSum += tSSS.SampleLevel(
                LinearClampClamp, sampleUv, 0.0);
#endif
            sampleCount += 1.0;
            aoSum += neighbor.a;
            indirectSum += neighbor.rgb * neighborWeight;
            weightSum += neighborWeight;
        }
    }

    output.indirect = float4(
        indirectSum / weightSum, aoSum / sampleCount);
#if PS_SSS_COUNT
    output.shadows = shadowSum / sampleCount;
#endif
    return output;
}
