#if PS_SSS_COUNT
struct ShadowRange
{
    float length;
    float invNear;
    float stepLength;
    float invTravel;
};

ShadowRange ShadowDistances(float depthFade, float nearFade, float reach)
{
    ShadowRange ray;
    ray.length = depthFade * reach + 0.1;
    ray.invNear = rcp(ray.length * (nearFade * -0.5 + 0.75));
    ray.stepLength = ray.length * 0.125;
    ray.invTravel = rcp(ray.length * 4.0);
    return ray;
}

struct ShadowSample
{
    float3 origin;
    float nearFade;
#if PS_CASCADE
    ShadowRange sun;
#endif
    float jitterScale;
    float jitter;
    float fade;
};

// Trace eight steps towards a light. When a sample lies in front of the ray,
// shorten the next step. A sample just behind the ray lengthens it.
float TraceScreenShadow(IndirectSurface surface, ShadowSample shadow,
                        float3 lightDirection, float facing, bool directional)
{
    float bias = dot(surface.depthFade.xx, shadow.jitterScale.xx);
    float3 ray = normalize(bias - lightDirection);
    ShadowRange rayRange;
#if PS_CASCADE
    if (directional)
        rayRange = shadow.sun;
    else
#endif
        rayRange = ShadowDistances(surface.depthFade, shadow.nearFade, saturate(facing) * 22.0 + 7.9);

    float stepLength = rayRange.stepLength;
    float behind = rayRange.length * -0.5;
    behind *= directional ? saturate((facing + 1.0) * (4.0 / 3.0)) : saturate(facing * 0.5 + 0.5);
    float invBehind = rcp(behind);

    float2 slope = (shadow.origin.xy * ray.z - shadow.origin.z * ray.xy) * cb_vViewToScreenScale;
    slope *= cb_settings.vRenderScale;
    float magnitude = max(0.0001, length(slope));
    float pixelStep = (magnitude / (shadow.origin.z * shadow.origin.z)) * stepLength;
    float2 stepUv = (slope / magnitude) * pixelStep;
    float stepDepth = -ray.z * stepLength;
    float4 clip = mul(cb_xViewToProjection, float4(shadow.origin, 1.0));
    float2 uv = (clip.xy / clip.w * float2(0.5, -0.5) + 0.5) * cb_settings.vRenderScale + stepUv * shadow.jitter;
    float expected = -shadow.origin.z + stepDepth * shadow.jitter;
    float travel = shadow.jitter * stepLength;
    float occlusion = 0.0;

    [unroll]
    for (int step = 0; step < 8; ++step)
    {
        travel += stepLength;
        uv += stepUv;
        expected += stepDepth;
        if (all(uv > 0.0) && all(uv < cb_settings.vRenderScale))
        {
            float difference = expected - ReadAoDepth(uv, surface.mip);
            if (difference > behind && difference < rayRange.length)
            {
                if (difference > 0.0)
                {
                    float t = min(1.0, travel * rayRange.invTravel);
                    t *= t;
                    occlusion = occlusion - t * t + 1.0;
                    stepLength *= 0.85;
                    stepUv *= 0.85;
                    stepDepth *= 0.85;
                }
                else
                {
                    stepLength *= 1.2;
                    stepUv *= 1.2;
                    stepDepth *= 1.2;
                    float attenuation = min(1.0, travel * rayRange.invNear);
                    float weight = 1.0 - saturate(difference * invBehind);
                    float square = weight * weight;
                    float invRoot = rsqrt(max(0.0001, weight));
                    float contribution = directional ? rsqrt(rsqrt(invRoot)) : square * invRoot;
                    occlusion += contribution * attenuation;
                }
            }
        }
    }
    return 1.0 - (occlusion * shadow.fade) * 0.125;
}

ScreenShadows ScreenShadowVisibility(IndirectSurface surface)
{
    ShadowSample shadow;
    shadow.nearFade = saturate((surface.depth - 2.0) * 0.25);
    float depth = ReadAoDepth(surface.uv, surface.mip);
    shadow.origin = float3(ViewPlane(surface.screenUv) * depth, -depth);
#if PS_CASCADE
    shadow.sun = ShadowDistances(surface.depthFade, shadow.nearFade, 29.9);
#endif
    shadow.jitterScale = surface.depthFade * -1.5 + 1.75;
    shadow.jitter = surface.jitter * shadow.jitterScale + 0.00125;
    float4 visibility = 1.0;
#if PS_CASCADE
    shadow.fade = surface.visibility * (surface.clutter ? 0.6 : 1.0);
    float facing = dot(surface.normal, cb_vDirectionalLightDirectionView);
    if (facing < 0.33)
        visibility.x = TraceScreenShadow(surface, shadow, cb_vDirectionalLightDirectionView,
                                           facing, true);
#endif
#if PS_SSS_COUNT > 1 || !PS_CASCADE
    MaterialCluster cluster = surface.cluster;
    shadow.fade = surface.visibility * (surface.clutter ? 0.8 : 1.0);
    if (cluster.header & cb_settings.uSSMask)
    {
        [unroll]
#if PS_CASCADE
        for (int i = 1; i < PS_SSS_COUNT; ++i)
#else
        for (int i = 0; i < PS_SSS_COUNT; ++i)
#endif
        {
            uint word = cluster.firstWord + cb_settings.arrSsLight[i].uWordIndex;
            if (sbVoxelLightIds[word] & cb_settings.arrSsLight[i].uBitIndex)
            {
                float3 direction = normalize(shadow.origin - cb_settings.arrSsLight[i].vPointView);
                float pointFacing = dot(surface.normal, direction);
                if (pointFacing < 0.33)
                    visibility[i] = TraceScreenShadow(surface, shadow, direction, pointFacing, false);
            }
        }
    }
#endif
    return (ScreenShadows)visibility;
}
#endif
