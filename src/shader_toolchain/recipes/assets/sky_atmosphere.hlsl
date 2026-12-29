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

float3 SkySunlight(float3 viewRay, float dither, out float weight)
{
    float alignment = saturate(dot(-cb_vDirectionalLightDirectionView, viewRay));
    float3 thresholds = lerp(float3(0.9945, 0.996, 0.60), float3(0.98, 0.997, 0.70), cb_fTodFactor);
    float disc = smoothstep(thresholds.x, thresholds.y, alignment);
    float glow = smoothstep(thresholds.z, 1.0, alignment) * 0.7;
    glow *= glow;
    glow *= glow;

    float luminance = dot(cb_vDirectionalLightColor, float3(0.299, 0.587, 0.114));
    float scale = (1.0 - luminance) * 2.7 + 1.0;
    float3 color = saturate(cb_vDirectionalLightColor * scale + dither);
    weight = disc + glow;
    return color * disc + color * glow;
}

float3 SkyColor(float3 viewRay, float3 worldRay, float dither)
{
    float zenith = min(1.0, acos(worldRay.z) * (2.0 / 3.14159265));
    float horizon = 1.0 - zenith;
    float3 sky = tColorMap.SampleLevel(
        LinearWrapClamp_s, float2(cb_fTimeOfDay, horizon + dither), 0.0);
    sky *= cb_fDirectionalLightMapMul;

    float fog = 1.0 - horizon;
    fog *= fog;
    fog *= fog;
    float4 horizonFog = cb_fogs[0].cb_vHorizonFog;
    sky = lerp(sky, horizonFog.rgb, fog * horizonFog.a);

    float weight;
    float3 sunlight = SkySunlight(viewRay, dither, weight);
    float3 combined = lerp(sky + sunlight, sunlight, weight);
    bool cameraSubmerged = viewToWorld._m23 < cb_fWaterSurface;
    bool raySubmerged = worldRay.z * 500.0 + viewToWorld._m23 + cb_fWaterSurface < 0.0;
    return cameraSubmerged && raySubmerged ? cb_fogs[1].cb_vHorizonFog.rgb : combined;
}
