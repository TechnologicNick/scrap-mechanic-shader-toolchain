#if PS_SSS_COUNT
// Project an eight-step ray. A sample in front of the ray shortens
// the next step, while a sample just behind it lengthens the step.
float TraceScreenShadow(IndirectSurface surface, float3 origin, float3 lightDirection,
                        float facing, bool directional, bool reduced)
{
    float distanceFade = saturate(surface.depth * 0.002);
    float jitterScale = distanceFade * -1.5 + 1.75;
    float jitter = (abs(surface.noise) + abs(surface.noise)) * jitterScale + 0.00125;
    float fade = (1.0 - distanceFade * distanceFade) * (reduced ? (directional ? 0.6 : 0.8) : 1.0);

    float bias = dot(distanceFade.xx, jitterScale.xx);
    float3 ray = normalize(bias - lightDirection);
    float reach = directional ? 29.9 : saturate(facing) * 22.0 + 7.9;
    float range = distanceFade * reach + 0.1;
    float nearFade = saturate((surface.depth - 2.0) * 0.25);
    float invNear = rcp(range * (nearFade * -0.5 + 0.75));
    float invTravel = rcp(range * 4.0);
    float behind = range * -0.5;
    behind *= directional ? saturate((facing + 1.0) * (4.0 / 3.0)) : saturate(facing * 0.5 + 0.5);
    float invBehind = rcp(behind);

    float stepLength = range * 0.125;
    float stepDepth = -ray.z * stepLength;
    float2 slope = (origin.xy * ray.z - origin.z * ray.xy) * cb_vViewToScreenScale;
    slope *= cb_settings.vRenderScale;
    float magnitude = max(0.0001, length(slope));
    float2 stepUv = (slope / magnitude) * (stepLength * (magnitude / (origin.z * origin.z)));
    float4 clip = mul(cb_xViewToProjection, float4(origin, 1.0));
    float2 uv = (clip.xy / clip.w * float2(0.5, -0.5) + 0.5) * cb_settings.vRenderScale + stepUv * jitter;
    float expected = -origin.z + stepDepth * jitter;
    float travel = stepLength * jitter;
    float occlusion = 0.0;

    [unroll]
    for (int step = 0; step < 8; ++step)
    {
        uv += stepUv;
        expected += stepDepth;
        travel += stepLength;
        if (all(uv > 0.0) && all(uv < cb_settings.vRenderScale))
        {
            float difference = expected - ReadAoDepth(uv, surface.mip);
            if (difference > behind && difference < range)
            {
                if (difference > 0.0)
                {
                    float t = min(1.0, invTravel * travel);
                    t *= t;
                    occlusion = occlusion - t * t + 1.0;
                    stepLength *= 0.85;
                    stepDepth *= 0.85;
                    stepUv *= 0.85;
                }
                else
                {
                    float weight = 1.0 - saturate(invBehind * difference);
                    float invRoot = rsqrt(max(0.0001, weight));
                    float contribution = directional ? rsqrt(rsqrt(invRoot)) : weight * weight * invRoot;
                    occlusion += contribution * min(1.0, invNear * travel);
                    stepLength *= 1.2;
                    stepDepth *= 1.2;
                    stepUv *= 1.2;
                }
            }
        }
    }
    return 1.0 - (fade * occlusion) * 0.125;
}

ScreenShadows ScreenShadowVisibility(IndirectSurface surface)
{
    uint4 tags = uint4(tMaterial.GatherAlpha(PointClampClamp_s, surface.uv) * 255.0 + 0.5);
    bool reduced = any((tags & 7u) == 2u);
    float depth = ReadAoDepth(surface.uv, surface.mip);
    float3 origin = float3(ViewPlane(surface.screenUv) * depth, -depth);
    float4 visibility = 1.0;
#if PS_CASCADE
    float facing = dot(surface.normal, cb_vDirectionalLightDirectionView);
    if (facing < 0.33)
        visibility.x = TraceScreenShadow(surface, origin, cb_vDirectionalLightDirectionView,
                                         facing, true, reduced);
#endif
#if PS_SSS_COUNT > 1 || !PS_CASCADE
    MaterialCluster cluster = surface.cluster;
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
                float3 direction = normalize(origin - cb_settings.arrSsLight[i].vPointView);
                float pointFacing = dot(surface.normal, direction);
                if (pointFacing < 0.33)
                    visibility[i] = TraceScreenShadow(surface, origin, direction, pointFacing,
                                                     false, reduced);
            }
        }
    }
#endif
    return (ScreenShadows)visibility;
}
#endif
