#if SM_UPSCALE_HISTORY
// Volatile pixels use the unprojected UV. They still retain some history
// when the render scale is stable. A negative neighbor marks the whole quad.
struct UpscaleHistory
{
    float nearWeight;
    float cameraStability;
#if SM_UPSCALE_FILTER
    float depthWeight;
    float volatility;
    float stability;
#endif
#if PS_INDIRECT
    float shininessPower;
    float distance;
    float3 indirect;
#endif
#if SM_UPSCALE_VISIBILITY
    float2 occlusion;
#endif
#if PS_SSS
    float4 shadows;
#endif
};

float CameraMotion()
{
    return length(viewToWorld._m03_m13_m23 - cb_xPrevViewToWorld._m03_m13_m23);
}

#if PS_SSS
// Screen-space lights can move to different channels between frames.
float4 PreviousScreenShadows(float2 uv)
{
    float4 history = tTemporalSSS.SampleLevel(LinearClampClamp, uv, 0);
    uint4 channels = cb_settings.vuSSSwaps;
    return float4(history[channels.x], history[channels.y], history[channels.z], history[channels.w]);
}
#endif

UpscaleHistory ReadUpscaleHistory(float2 uv, float4 clip, float3 view, float depth, float shininess)
{
    UpscaleHistory history;
#if PS_INDIRECT
    float squared = shininess * shininess;
    history.shininessPower = squared * squared;
#endif
    float viewDistance = length(view);
    float2 previousUv = clip.xy / clip.w * float2(0.5, -0.5) + 0.5;
    previousUv *= cb_vPrevRenderScale;
#if PS_INDIRECT
    history.distance = max(0.0, depth - 2.0);
#endif
#if SM_UPSCALE_FILTER
    history.depthWeight = NearHistoryWeight(depth);
#endif
    history.nearWeight = 1.0 - saturate((viewDistance - 2.0) * 0.5);
    history.cameraStability = CameraStability(depth, CameraMotion());

    float4 neighbors = tVolatile.Gather(LinearClampClamp, uv);
    bool volatileQuad = any(neighbors < 0.0);
    float center = tVolatile.SampleLevel(LinearClampClamp, uv, 0);
#if SM_UPSCALE_FILTER
    history.volatility = volatileQuad ? -1.0 : center;
    float stability = 1.0 - abs(history.volatility);
    if (history.volatility < 0.0)
    {
        previousUv = uv;
        stability = (1.0 - stability) * (1.0 - history.depthWeight * 0.6);
    }
    history.stability = stability * cb_fRenderScaleStability;
#else
    bool invalid = volatileQuad || center < 0.0;
    previousUv = invalid ? uv : previousUv;
#endif
    previousUv = min(previousUv, cb_vPrevUvLimit);
#if PS_INDIRECT
    history.indirect = tTemporalIndirect.SampleLevel(LinearClampClamp, previousUv, 0);
#endif
#if SM_UPSCALE_VISIBILITY
    history.occlusion = tTemporalAo.SampleLevel(LinearClampClamp, previousUv, 0);
#endif
#if PS_SSS
    history.shadows = PreviousScreenShadows(previousUv);
#endif
    return history;
}

#if SM_UPSCALE_FILTER
float HistoryMotion(UpscaleHistory history)
{
    return history.volatility >= 0.0 ? lerp(0.4, 1.0, history.cameraStability) : 1.0;
}

float StabilityWeight(UpscaleHistory history)
{
    return lerp(0.125, 1.0, history.stability);
}
#endif

#if SM_UPSCALE_VISIBILITY
bool HistoryAcceptance(float current, bool similar, float lower, float upper)
{
    return similar && current >= lower && current < upper;
}

float VisibilityWeight(float current, bool similar, float nearWeight, float base)
{
#if PS_SHADER_QUALITY_HIGH
    const float response = 0.65;
#else
    const float response = 0.82;
#endif
#if PS_CASCADE
    bool accept = HistoryAcceptance(current, similar, 0.25, 0.75);
    float gate = lerp(float(accept), response, nearWeight);
    return base * gate;
#else
    return (nearWeight * base) * response;
#endif
}

// Temporal AO and cascade visibility share a texture but reject history
// at different thresholds. The near response also depends on frame rate.
float2 OcclusionWeights(UpscaleHistory history, float2 current, float depth)
{
#if SM_UPSCALE_AO
    float2 falloff = saturate(depth * float2(0.1, 0.5));
    // Form the differences in float32. Rounding literal 0.14 and 0.07
    // directly changes the last bit of both history coefficients.
    float2 base = float2(0.75, 0.82);
    float2 delta = falloff * (0.96 - base.y) + (base.yy - base);
    float2 response = cb_fFrameRateScale * delta + base;
    float cascadeResponse = response.y;
#else
    float cascadeResponse = lerp(0.82, 0.96, cb_fFrameRateScale * saturate(0.5 * depth));
#endif
#if !PS_DISABLE_CASCADE_TEMPORAL
    float cascadeWeight = cascadeResponse * lerp(0.4, 1.0, history.cameraStability);
#endif
    float2 weight = 0.0;
#if SM_UPSCALE_AO
    weight.x = (response.x * HistoryMotion(history)) * StabilityWeight(history) * history.depthWeight;
#endif
    bool2 similar = abs(current - history.occlusion) < float2(0.5, 0.75);
#if SM_UPSCALE_AO
    weight.x *= float(HistoryAcceptance(current.x, similar.x, 0.05, 0.95));
#endif
#if !PS_DISABLE_CASCADE_TEMPORAL
    weight.y = VisibilityWeight(current.y, similar.y, history.nearWeight, cascadeWeight);
#endif
    return weight;
}
#endif

#if PS_SSS
float ScreenShadowWeight(UpscaleHistory history, float blocked)
{
#if PS_CASCADE
    float weight = (blocked > 0.0001 ? 0.96 : 0.5) * HistoryMotion(history);
    weight *= StabilityWeight(history);
#elif PS_AO
    float weight = (HistoryMotion(history) * StabilityWeight(history)) * 0.5;
#else
    float motion = history.volatility >= 0.0 ? lerp(0.4, 1.0, history.cameraStability) * 0.5 : 0.5;
    float weight = motion * StabilityWeight(history);
#endif
    return weight * min(history.depthWeight, history.nearWeight);
}
#endif

#if PS_INDIRECT
float3 ResolveIndirect(float3 current, float shininess, UpscaleHistory history)
{
    float currentSum = dot(current, 1.0);
    float previousSum = dot(history.indirect, 1.0);
    float difference = previousSum - currentSum;
    float tolerance = shininess * 0.467 + 0.333;
    float motion = CameraMotion();
    float threshold = max(0.01, history.distance * 0.25);
    float motionWeight = 1.0 - min(motion / threshold, 1.0);

    float minimum = lerp(0.82, 0.7, history.shininessPower);
    float farWeight = lerp(0.82, 0.94, min(history.distance * 0.1, 1.0));
    float maximum = lerp(farWeight, 0.7, history.shininessPower);
    float response = lerp(minimum, maximum, cb_fFrameRateScale);

    motionWeight = history.volatility >= 0.0 ? lerp(0.4, 1.0, motionWeight) : 1.0;
    float weight = response * motionWeight;
    float error = abs(difference) / tolerance;
    float agreement = (1.0 - min(1.0, error * error)) * float(history.stability != 0.0);
    weight *= agreement;
    weight *= StabilityWeight(history);
    return lerp(current, history.indirect, weight * history.depthWeight);
}
#endif
#endif
