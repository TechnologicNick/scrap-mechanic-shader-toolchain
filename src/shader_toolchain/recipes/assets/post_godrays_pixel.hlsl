static const uint GOD_RAY_STEP_COUNT = 42;
static const float GOD_RAY_STEP_COUNT_RCP = 1.0 / float(GOD_RAY_STEP_COUNT - 1);
static const float SHADOW_FILTER_NORMALIZATION = 1.0 / 7.0;

struct GodRayPixelInput
{
    float4 position : SV_Position0;
    float2 uv : UV0;
    float2 unscaledUv : UNSCALED_UV0;
};

struct GodRayPixelOutput
{
    float4 color : SV_Target0;
    float4 history : SV_Target1;
};

float3 TransformWorldToCascade1(float3 worldPosition)
{
    return mul(cb_arrCascades[1], float4(worldPosition, 1.0)).xyz;
}

bool IsInsideCascade(float3 cascadePosition)
{
    return all(abs(cascadePosition - 0.5) <= 0.5);
}

float SampleSunShadow(float3 cascade)
{
    float2 texel = cb_vCascadeSize * cascade.xy + 0.5;
    float2 base = floor(texel);
    float2 f = texel - base;
    float3 uv = float3(base * cb_vCascadePixelSize, 1.0);
    return FilterShadowSeven(taCascades, sShadowSamplerLinear, uv, cascade.z, f);
}

#if PS_UNDER_WATER
float SampleWaterCaustics(float3 worldPosition, float lightTravelDistance)
{
    float3 distanceBands;
    float causticShape = WaterCausticPattern(
        WaterFlow(worldPosition), lightTravelDistance, 1.0 / 60.0, distanceBands);
    causticShape = log2(causticShape);
    causticShape = distanceBands.y * causticShape;
    causticShape = distanceBands.z * causticShape;
    causticShape = exp2(20.0 * causticShape);
    // The complement is rounded before the final subtraction.
    float distanceFade = 1.0 - (1.0 - saturate(0.2 * lightTravelDistance));
    return causticShape * distanceFade;
}
#endif

float2 ReprojectToPreviousFrame(float3 worldPosition, out bool valid)
{
    float3 previousClip = mul(cb_xPrevWorldToViewProjection, float4(worldPosition, 1.0)).xyw;

    valid = all(abs(previousClip.xy) < previousClip.z);
    float2 previousUv = previousClip.xy / previousClip.z;
    previousUv = previousUv * float2(0.5, -0.5) + 0.5;
    return cb_vPrevRenderScale * previousUv;
}

float3 EncodeHdrColor(float3 color)
{
    float3 encoded = pow(saturate(color), cb_hdr.fPow);
    encoded = encoded - cb_hdr.fBase;
    return saturate(cb_hdr.fRangeRcp * encoded);
}

// Reproject the last point reached by the march, even when it fell outside
// the second cascade. The two lighting modes use different maximum lengths.
float IntegrateGodRays(float3 viewRay, float viewDepth, out float3 rayEnd, out float lightFacing)
{
    float3 worldRay = normalize(mul((float3x3)viewToWorld, viewRay));

#if PS_UNDER_WATER
    lightFacing = dot(-cb_vDirectionalLightDirectionView, viewRay);
    lightFacing = lightFacing * 0.5 + 0.5;
    float stepLength = min(8.0, viewDepth) * GOD_RAY_STEP_COUNT_RCP;
#else
    lightFacing = 1.0 - max(0.0, dot(-cb_vDirectionalLightDirectionView, viewRay));
    lightFacing = 1.0 - lightFacing * lightFacing;
    float stepLength = min(16.0, viewDepth) * GOD_RAY_STEP_COUNT_RCP;
#endif

    // Under water, count positive light paths and reject the rest. In air,
    // only in-cascade samples count, and fully shadowed taps carry half weight.
    float integratedVisibility = 0.0;
    float sampleCount = 0.0;
    float3 worldPosition = viewToWorld._m03_m13_m23;
    float rejectedCount = 0.0;

    [loop]
    for (uint stepIndex = 0; stepIndex < GOD_RAY_STEP_COUNT; ++stepIndex)
    {
        worldPosition = worldRay * stepLength + worldPosition;
#if PS_UNDER_WATER
        float lightTravelDistance = WaterLightDistance(cb_fWaterSurface, worldPosition.z);
        if (lightTravelDistance > 0.0)
        {
            float contribution = SampleWaterCaustics(worldPosition, lightTravelDistance);
            float3 cascadePosition = TransformWorldToCascade1(worldPosition);
            if (IsInsideCascade(cascadePosition))
            {
                contribution = SampleSunShadow(cascadePosition) * contribution;
                contribution *= SHADOW_FILTER_NORMALIZATION;
            }
            integratedVisibility += contribution;
            sampleCount += 1.0;
        }
        else
        {
            rejectedCount += 1.0;
        }
#else
        float3 cascadePosition = TransformWorldToCascade1(worldPosition);
        if (IsInsideCascade(cascadePosition))
        {
            float filteredShadow = SampleSunShadow(cascadePosition);
            if (filteredShadow > 0.0)
            {
                integratedVisibility += filteredShadow * SHADOW_FILTER_NORMALIZATION;
            }
            else
            {
                rejectedCount += 1.0;
            }
            sampleCount += 1.0;
        }
#endif
    }

#if PS_UNDER_WATER
    float denominator = max(10.0, sampleCount - rejectedCount);
    float currentVisibility = integratedVisibility / denominator;
#else
    float denominator = max(10.0, sampleCount - rejectedCount * 0.5);
    float averageVisibility = integratedVisibility / denominator;
    float zeroVisibilityFraction = bool(sampleCount) ? rejectedCount / sampleCount : 0.0;
    float distanceFade = 1.0 - saturate(0.125 * viewDepth);
    distanceFade = 1.0 - distanceFade * distanceFade;
    zeroVisibilityFraction = max(cb_fTodFactor, zeroVisibilityFraction);
    distanceFade = zeroVisibilityFraction * distanceFade;
    float currentVisibility = averageVisibility * distanceFade;
#endif
    rayEnd = worldPosition;
    return currentVisibility;
}

float ResolveGodRays(float visibility, float3 worldPosition, float2 screenUv)
{
    bool historyValid;
    float2 previousUv = ReprojectToPreviousFrame(worldPosition, historyValid);
    float previousVisibility = 0.0;
    float historyWeight = 0.0;
    if (historyValid)
    {
        previousVisibility = tTemporal.SampleLevel(LinearClampClamp, previousUv, 0.0);
        float volatility = tVolatile.SampleLevel(LinearClampClamp, screenUv, 0.0);
        historyWeight = 1.0 - abs(volatility);
    }

#if PS_UNDER_WATER
    historyWeight *= 0.5;
#else
    historyWeight *= 0.8;
#endif
    return lerp(visibility, previousVisibility, historyWeight);
}

GodRayPixelOutput mainPS(GodRayPixelInput input)
{
    float viewDepth = tHzb.SampleLevel(PointClampClamp, input.uv, 0.0);
    float3 viewRay = normalize(ReconstructViewPosition(input.unscaledUv, viewDepth));
    float3 rayEnd;
    float lightFacing;
    float visibility = IntegrateGodRays(viewRay, viewDepth, rayEnd, lightFacing);
    float resolvedVisibility = ResolveGodRays(visibility, rayEnd, input.unscaledUv);

#if PS_UNDER_WATER
    lightFacing = max(0.5, lightFacing);
    lightFacing = cb_fGodRaysIntensity * lightFacing;
    lightFacing = cb_fGodRaysCloudCover * lightFacing;
    lightFacing = resolvedVisibility * lightFacing;
    float3 godRayColor = EncodeHdrColor(cb_vDirectionalLightColor);
    godRayColor *= max(0.5, cb_fDirectionalLightIntensity);
#else
    lightFacing = cb_fGodRaysCloudCover * lightFacing;
    lightFacing = resolvedVisibility * lightFacing;
    float3 godRayColor = EncodeHdrColor(cb_vGodRaysColor);
#endif

    GodRayPixelOutput output;
    output.color = float4(godRayColor * lightFacing, 1.0);
    output.history = float4(resolvedVisibility.xxx, 1.0);
    return output;
}
