#if SM_UPSCALE_HISTORY
bool HistoryAcceptance(float current, float previous, float limit, float lower, float upper)
{
    bool accept = abs(current - previous) < limit;
    accept = current >= lower && accept;
    accept = current < upper && accept;
    return accept;
}

float VisibilityWeight(float current, float previous, float nearWeight, float base)
{
#if PS_SHADER_QUALITY_HIGH
    // Preserve the rounded float32 difference between 0.65 and 1.
    const float response = 0.65;
    const float acceptedDelta = -0.350000024;
#else
    const float response = 0.82;
    const float acceptedDelta = -0.18;
#endif
#if PS_CASCADE
    bool accept = HistoryAcceptance(current, previous, 0.75, 0.25, 0.75);
    float gate = nearWeight * (accept ? acceptedDelta : response) + (accept ? 1.0 : 0.0);
    return gate * base;
#else
    return (base * nearWeight) * response;
#endif
}

#if PS_INDIRECT
float3 ResolveIndirect(float3 current, float3 previous, float edge, float depth, float motion,
                       bool reproject, float stability, float depthWeight)
{
    float distance = max(0.0, depth - 2.0);
    float threshold = max(0.01, distance * 0.25);
    float motionWeight = 1.0 - min(1.0, motion / threshold);
    motionWeight = reproject ? lerp(0.4, 1.0, motionWeight) : 1.0;

    float edgePower = edge * edge;
    edgePower *= edgePower;
    float minimum = lerp(0.82, 0.7, edgePower);
    float farWeight = lerp(0.82, 0.94, min(distance * 0.1, 1.0));
    float maximum = lerp(farWeight, 0.7, edgePower);
    float response = lerp(minimum, maximum, cb_fFrameRateScale);

    float currentSum = dot(current, 1.0);
    float previousSum = dot(previous, 1.0);
    float difference = previousSum - currentSum;
    float error = abs(difference) / (edge * 0.467 + 0.333);
    float agreement = (1.0 - min(1.0, error * error)) * float(stability != 0.0);
    float weight = (response * motionWeight) * agreement;
    weight *= lerp(0.125, 1.0, stability);
    return lerp(current, previous, weight * depthWeight);
}
#endif

#if PS_SSS
// The order of lights can change between frames. Each current channel
// selects its counterpart in the previous frame before blending.
float4 PreviousScreenShadows(float2 uv)
{
    float4 history = tTemporalSSS.SampleLevel(LinearClampClamp, uv, 0);
    uint4 channels = cb_settings.vuSSSwaps;
    return float4(history[channels.x], history[channels.y], history[channels.z], history[channels.w]);
}
#endif

void ResolveHistory(float2 uv, float3 view, float3 world, inout UpscaledLight light)
{
    float4 clip = mul(cb_xPrevWorldToViewProjection, float4(world, 1));
    if (all(abs(clip.xy) < clip.w))
    {
        float2 previousUv = clip.xy / clip.w * float2(0.5, -0.5) + 0.5;
        previousUv *= cb_vPrevRenderScale;
        float depth = -view.z;
        float nearWeight = 1.0 - saturate((length(view) - 2.0) * 0.5);
        float motion = length(viewToWorld._m03_m13_m23 - cb_xPrevViewToWorld._m03_m13_m23);
        float cameraStability = CameraStability(depth, motion);
        float motionWeight = lerp(0.4, 1.0, cameraStability);

        float4 neighbors = tVolatile.Gather(LinearClampClamp, uv);
        float center = tVolatile.SampleLevel(LinearClampClamp, uv, 0);
#if SM_UPSCALE_FILTER
        float depthWeight = NearHistoryWeight(depth);
        float volatility = any(neighbors < 0.0) ? -1.0 : center;
        float stability = 1.0 - abs(volatility);
        if (volatility < 0.0)
        {
            previousUv = uv;
            stability = (1.0 - stability) * (1.0 - depthWeight * 0.6);
        }
        stability *= cb_fRenderScaleStability;
        bool reproject = volatility >= 0.0;
        float historyMotion = reproject ? motionWeight : 1.0;
        float stabilityWeight = lerp(0.125, 1.0, stability);
#else
        bool invalid = any(neighbors < 0.0) || center < 0.0;
        previousUv = invalid ? uv : previousUv;
#endif
        previousUv = min(previousUv, cb_vPrevUvLimit);
#if SM_UPSCALE_AO || (PS_CASCADE && !PS_DISABLE_CASCADE_TEMPORAL)
        float2 previous = tTemporalAo.SampleLevel(LinearClampClamp, previousUv, 0);
        float2 current = float2(light.indirectAo.w, light.cascade);
        float2 weight = 0.0;
#if SM_UPSCALE_AO
        float2 response = saturate(depth * float2(0.1, 0.5)) * 0.139999986 + float2(0.0699999928, 0.0);
        response = response * cb_fFrameRateScale + float2(0.75, 0.82);
        weight.x = (historyMotion * response.x) * stabilityWeight * depthWeight;
        weight.x *= float(HistoryAcceptance(current.x, previous.x, 0.5, 0.05, 0.95));
        float cascadeResponse = response.y;
#else
        float cascadeResponse = lerp(0.82, 0.96, cb_fFrameRateScale * saturate(0.5 * depth));
#endif
#if !PS_DISABLE_CASCADE_TEMPORAL
        weight.y = VisibilityWeight(current.y, previous.y, nearWeight, motionWeight * cascadeResponse);
#endif
        float2 resolved = lerp(current, previous, weight);
#if SM_UPSCALE_AO
        light.indirectAo.w = resolved.x;
#endif
#if !PS_DISABLE_CASCADE_TEMPORAL
        light.cascade = resolved.y;
#endif
#endif
#if PS_SSS
        float4 previousShadows = PreviousScreenShadows(previousUv);
#if PS_CASCADE
        float shadowWeight = (light.blocked > 0.0001 ? 0.96 : 0.5) * historyMotion;
        shadowWeight *= stabilityWeight;
#elif PS_AO
        float shadowWeight = (historyMotion * stabilityWeight) * 0.5;
#else
        float shadowWeight = (reproject ? motionWeight * 0.5 : 0.5) * stabilityWeight;
#endif
        shadowWeight *= min(depthWeight, nearWeight);
        light.shadows = lerp(light.shadows, previousShadows, shadowWeight);
#endif
#if PS_INDIRECT
        float3 previousLight = tTemporalIndirect.SampleLevel(LinearClampClamp, previousUv, 0);
        light.indirectAo.xyz = ResolveIndirect(light.indirectAo.xyz, previousLight,
            light.edge, depth, motion, reproject, stability, depthWeight);
#endif
    }
}
#endif
