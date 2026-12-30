#if PS_CASCADE
struct SunReceiver
{
    float depth;
    float3 world;
    float3 normal;
};

// Some passes evaluate shadows at full-resolution device depth while
// keeping the HZB position for previous-frame reprojection.
SunReceiver ReadSunReceiver(uint2 pixel, float2 corner, float3 view, float3 world, float depth)
{
    SunReceiver receiver;
#if PS_CASCADE_FROM_DEPTH
#if ORTHO
    // An orthographic ray has fixed XY coordinates in view space.
    float3 planeWorld = mul((float3x2)viewToWorld, view.xy);
#endif
    float deviceDepth = tDepth.Load(int3(pixel, 0));
    receiver.depth = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + deviceDepth);
#if ORTHO
    receiver.world = planeWorld + viewToWorld._m02_m12_m22 * (-receiver.depth) + viewToWorld._m03_m13_m23;
#else
    float3 shadowView = PositionAtDepth(corner, receiver.depth);
    receiver.world = mul(viewToWorld, float4(shadowView, 1)).xyz;
#endif
#else
    receiver.depth = depth;
    receiver.world = world;
#endif
    receiver.normal = DecodeOctNormal(tNormal.Load(int3(pixel, 0)));
    return receiver;
}

float SunVisibility(SunReceiver receiver)
{
    float cameraFade = 1.0 - receiver.depth * cb_vInverseCameraRange.x;
    float shadow = CascadeVisibility(receiver.world, cameraFade);
    float facing = dot(receiver.normal, -cb_vDirectionalLightDirectionView);
    return saturate(shadow * smoothstep(-0.4, 0.2, facing));
}

#if PS_SSS
// X is the blocked fraction used for temporal weighting. Y is the
// transmission that gates the cascade lookup. Channel zero tracks the sun.
float2 SunCoverage(float screenShadow, float shadowDepth, float depth)
{
    bool useSurface = shadowDepth < 499.9;
#if PS_CASCADE_FROM_DEPTH
    useSurface = useSurface && shadowDepth >= depth;
#endif
#if PS_AO && !PS_INDIRECT
    float2 coverage = float2(1.0 - screenShadow, screenShadow);
#else
    // The packed path applies a multiply-add to both channels.
    float2 coverage = lerp(float2(1.0, 0.0), float2(0.0, 1.0), screenShadow);
#endif
    return useSurface ? coverage : float2(0.0, 1.0);
}

#if PS_AO
float ContactOcclusion(float transmission, float visibility, float depth)
{
    float contact = min(transmission, visibility);
    float amount = (saturate((depth - 4.0) * 0.001) * 0.25 + 0.075) * 0.5;
    float influence = amount * (1.0 - visibility) + amount;
    return (1.0 - contact) * influence;
}
#endif
#endif
#endif
