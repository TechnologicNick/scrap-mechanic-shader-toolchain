static const uint GOD_RAY_STEP_COUNT = 42;
static const float GOD_RAY_STEP_COUNT_RCP = 1.0 / 41.0;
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

float3 ReconstructNormalizedViewRay(float2 unscaledUv, float viewDepth)
{
    float2 screenPosition = unscaledUv * float2(1.0, -1.0) + float2(0.0, 1.0);
    screenPosition = screenPosition * 2.0 - 1.0;
    float2 viewPlane = cb_vNearFarViewCorner.zw * screenPosition;
    float3 viewPosition = float3(viewPlane * viewDepth, -viewDepth);
    return normalize(viewPosition);
}

float3 TransformViewRayToWorld(float3 viewRay)
{
    return normalize(mul((float3x3)viewToWorld, viewRay));
}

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
    float2 texel = cascade.xy * cb_vCascadeSize + 0.5;
    float2 base = floor(texel);
    float3 uv = float3(base * cb_vCascadePixelSize, 1.0);
    return FilterShadowSeven(taCascades, sShadowSamplerLinear_s, uv, cascade.z, texel - base);
}

#if PS_UNDER_WATER
float SampleWaterCaustics(float3 worldPosition, float lightTravelDistance)
{
    float2 waterUv = cb_vWaterScroll + worldPosition.xy;
    float curvedDistance = 0.25 * lightTravelDistance * lightTravelDistance;
    curvedDistance = min(curvedDistance, lightTravelDistance);
    waterUv = cb_vDirectionalLightToWaterWorld.xy * curvedDistance + waterUv;

    float4 distanceBands =
        float4(0.1, 0.05, 1.0 / 60.0, 0.25) * lightTravelDistance;
    float wholeBand = floor(distanceBands.w);
    float3 bandWindow = float3(-2.0, 1.0, -1.0) + wholeBand;
    bandWindow.xz = saturate(0.01 * bandWindow.xz);
    bandWindow.xz = 1.0 - bandWindow.xz;

    float firstScale = bandWindow.x * wholeBand;
    firstScale = max(0.1, 1.25 - firstScale * 0.3);
    float secondScale = bandWindow.y * bandWindow.z;
    secondScale = max(0.1, 1.25 - secondScale * 0.3);

    waterUv /= cb_fWaterMapPatchSize;
    distanceBands.xyz = saturate(distanceBands.xyz);
    distanceBands.xy = 1.0 - distanceBands.xy + float2(0.0, 1.0);
    distanceBands.x += distanceBands.x;

    float2 firstNormal = tWaterNormal.SampleLevel(
        LinearWrapWrap_s, waterUv * firstScale, distanceBands.x);
    float2 secondNormal = tWaterNormal.SampleLevel(
        LinearWrapWrap_s, waterUv * secondScale, distanceBands.x);
    float bandBlend = (lightTravelDistance - wholeBand * 4.0) * 0.25;
    float2 blendedNormal = lerp(firstNormal, secondNormal, bandBlend);
    blendedNormal = blendedNormal * 2.0 - 1.0;

    float causticShape = 1.0 - min(1.0, abs(dot(blendedNormal, 1.0)));
    causticShape = log2(causticShape);
    causticShape = distanceBands.y * causticShape;
    causticShape = distanceBands.z * causticShape;
    causticShape = exp2(20.0 * causticShape);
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

GodRayPixelOutput mainPS(GodRayPixelInput input)
{
    GodRayPixelOutput output;
    float viewDepth = tHzb.SampleLevel(PointClampClamp_s, input.uv, 0.0);
    float3 viewRay = ReconstructNormalizedViewRay(input.unscaledUv, viewDepth);
    float3 worldRay = TransformViewRayToWorld(viewRay);
    float3 worldPosition = viewToWorld._m03_m13_m23;

#if PS_UNDER_WATER
    float lightFacing = dot(-cb_vDirectionalLightDirectionView, viewRay);
    lightFacing = lightFacing * 0.5 + 0.5;
    float stepLength = min(8.0, viewDepth) * GOD_RAY_STEP_COUNT_RCP;
    bool waterLightHasHeight =
        1.1920929e-7 < cb_vDirectionalLightToWaterWorld.z;
    float integratedVisibility = 0.0;
    float acceptedSamples = 0.0;
    float rejectedSamples = 0.0;

    [loop]
    for (uint stepIndex = 0; stepIndex < GOD_RAY_STEP_COUNT; ++stepIndex)
    {
        worldPosition = worldRay * stepLength + worldPosition;
        float lightTravelDistance =
            (cb_fWaterSurface - worldPosition.z)
            / cb_vDirectionalLightToWaterWorld.z;
        lightTravelDistance = waterLightHasHeight ? lightTravelDistance : 0.0;
        if (lightTravelDistance > 0.0)
        {
            float contribution =
                SampleWaterCaustics(worldPosition, lightTravelDistance);
            float3 cascadePosition = TransformWorldToCascade1(worldPosition);
            if (IsInsideCascade(cascadePosition))
            {
                contribution *= SampleSunShadow(cascadePosition);
                contribution *= SHADOW_FILTER_NORMALIZATION;
            }
            integratedVisibility = contribution + integratedVisibility;
            acceptedSamples = 1.0 + acceptedSamples;
        }
        else
        {
            rejectedSamples = 1.0 + rejectedSamples;
        }
    }

    float denominator = max(10.0, acceptedSamples - rejectedSamples);
    float currentVisibility = integratedVisibility / denominator;
#else
    float lightFacing = 1.0 - max(0.0, dot(-cb_vDirectionalLightDirectionView, viewRay));
    lightFacing = 1.0 - lightFacing * lightFacing;
    float stepLength = min(16.0, viewDepth) * GOD_RAY_STEP_COUNT_RCP;
    float integratedVisibility = 0.0;
    float zeroVisibilitySamples = 0.0;
    float cascadeSamples = 0.0;

    [loop]
    for (uint stepIndex = 0; stepIndex < GOD_RAY_STEP_COUNT; ++stepIndex)
    {
        worldPosition = worldRay * stepLength + worldPosition;
        float3 cascadePosition = TransformWorldToCascade1(worldPosition);
        if (IsInsideCascade(cascadePosition))
        {
            float filteredShadow = SampleSunShadow(cascadePosition);
            if (filteredShadow > 0.0)
            {
                integratedVisibility =
                    filteredShadow * SHADOW_FILTER_NORMALIZATION
                    + integratedVisibility;
            }
            else
            {
                zeroVisibilitySamples = 1.0 + zeroVisibilitySamples;
            }
            cascadeSamples = 1.0 + cascadeSamples;
        }
    }

    float denominator = max(10.0, cascadeSamples - zeroVisibilitySamples * 0.5);
    float averageVisibility = integratedVisibility / denominator;
    float zeroVisibilityFraction = zeroVisibilitySamples / cascadeSamples;
    zeroVisibilityFraction = cascadeSamples != 0.0 ? zeroVisibilityFraction : 0.0;
    float distanceFade = 1.0 - saturate(0.125 * viewDepth);
    distanceFade = 1.0 - distanceFade * distanceFade;
    zeroVisibilityFraction = max(cb_fTodFactor, zeroVisibilityFraction);
    distanceFade = zeroVisibilityFraction * distanceFade;
    float currentVisibility = averageVisibility * distanceFade;
#endif

    bool historyValid;
    float2 previousUv = ReprojectToPreviousFrame(worldPosition, historyValid);
    float previousVisibility = 0.0;
    float historyWeight = 0.0;
    if (historyValid)
    {
        previousVisibility =
            tTemporal.SampleLevel(LinearClampClamp_s, previousUv, 0.0);
        float volatility =
            tVolatile.SampleLevel(LinearClampClamp_s, input.unscaledUv, 0.0);
        historyWeight = 1.0 - abs(volatility);
    }

#if PS_UNDER_WATER
    historyWeight *= 0.5;
#else
    historyWeight *= 0.8;
#endif
    float resolvedVisibility = lerp(currentVisibility, previousVisibility, historyWeight);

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

    output.color = float4(godRayColor * lightFacing, 1.0);
    output.history = float4(resolvedVisibility.xxx, 1.0);
    return output;
}
