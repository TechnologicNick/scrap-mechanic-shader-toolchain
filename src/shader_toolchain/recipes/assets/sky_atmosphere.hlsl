// Both the sky pass and the cloud pass use a Z-up world and the same
// horizon lookup. The horizontal texture coordinate follows the time of day.
float3 SkyViewRay(float2 uv)
{
    float2 screen = uv * float2(1.0, -1.0) + float2(0.0, 1.0);
    float2 ray = cb_vNearFarViewCorner.zw * (screen * 2.0 - 1.0);
    return normalize(float3(ray, -1.0));
}

float3 SkyWorldRay(float3 viewRay)
{
    return normalize(mul((float3x3)viewToWorld, viewRay));
}

struct SkyLight
{
    float3 color;
    float disc;
    float glow;
};

SkyLight SkySunlight(float3 viewRay, float dither)
{
    float alignment = saturate(dot(-cb_vDirectionalLightDirectionView, viewRay));
    float3 thresholds = lerp(float3(0.9945, 0.996, 0.60), float3(0.98, 0.997, 0.70), cb_fTodFactor);
    SkyLight sun;
    sun.disc = smoothstep(thresholds.x, thresholds.y, alignment);
    sun.glow = smoothstep(thresholds.z, 1.0, alignment) * 0.7;
    sun.glow *= sun.glow;
    sun.glow *= sun.glow;

    float luminance = dot(cb_vDirectionalLightColor, float3(0.299, 0.587, 0.114));
    float scale = (1.0 - luminance) * 2.7 + 1.0;
    float3 color = saturate(cb_vDirectionalLightColor * scale + dither);
    sun.color = color * sun.disc + color * sun.glow;
    return sun;
}

float3 SkyColor(float3 viewRay, float3 worldRay, float dither)
{
    float angle = acos(worldRay.z);
    SkyLight sun = SkySunlight(viewRay, dither);
    float zenith = min(1.0, angle * (2.0 / 3.14159265));
    float horizon = 1.0 - zenith;
    float3 sky = tColorMap.SampleLevel(
        LinearWrapClamp, float2(cb_fTimeOfDay, horizon + dither), 0.0);
    sky *= cb_fDirectionalLightMapMul;

    float fog = 1.0 - horizon;
    fog *= fog;
    fog *= fog;
    float4 horizonFog = cb_fogs[0].cb_vHorizonFog;
    sky = lerp(sky, horizonFog.rgb, fog * horizonFog.a);

    bool cameraSubmerged = viewToWorld._m23 < cb_fWaterSurface;
    bool raySubmerged = worldRay.z * 500.0 + viewToWorld._m23 + cb_fWaterSurface < 0.0;
    bool underwater = cameraSubmerged && raySubmerged;
    float3 combined = lerp(sky + sun.color, sun.color, sun.disc + sun.glow);
    return underwater ? cb_fogs[1].cb_vHorizonFog.rgb : combined;
}
