static const float WEATHER_SCALE = 9.2307695e-5;
static const float VOLUME_SCALE = 0.00054;
static const float MIN_CONFIDENCE = 1.0 / 255.0;

struct CloudPixelOutput
{
    float4 color : SV_Target0;
    float2 history : SV_Target1;
};

#if PS_DEPTH_TEST
bool HasVisibleCloudPixel(float2 uv)
{
    uint2 size = cb_clouds.vuDepthSize;
    int2 center = int2(uv * float2(size));
    // Scan a 3x3 grid with a four-pixel stride. The original advances
    // the outer loop past its end on the first visible depth sample.
    int y;
    [unroll] for (y = -1; y <= 1; ++y)
    {
        [unroll] for (int x = -1; x <= 1; ++x)
        {
            uint2 pixel = min(size, uint2(center + int2(x, y) * 4));
            float depth = tDepth.Load(int3(pixel, 0));
            float distance = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + depth);
            if (distance >= cb_clouds.fDepthCheckDistance)
            {
                y = 4;
                break;
            }
        }
    }
    return y == 5;
}
#endif

float CloudHorizonFade(float3 worldRay)
{
    float farHeight = worldRay.z * 6000.0 + viewToWorld._m23;
    float fade = 1.0 - saturate((farHeight - 10.0) * 0.0002);
    float power = saturate(viewToWorld._m23 * 0.1) * 10.0 + 8.0;
    return pow(fade, power);
}

float ShellEntryDistance(float3 worldRay)
{
    float projected = cb_clouds.fPlanetCameraDistanceZ * worldRay.z;
    float root = sqrt(max(0.0, projected * projected - cb_clouds.fC));
    return max(-projected + root, -projected - root);
}

float CloudBoundary(float weather, float height)
{
    float fraction = cb_clouds.fMaxHeightRcp * height;
    float envelope = 1.0 - fraction * weather * 1.5;
    envelope = max(0.01, 1.17 - pow(abs(envelope), 1.2));
    return 1.0 - min(1.0, (weather - cb_clouds.fCloudCoveragesInv) / envelope);
}

void AccumulateLight(float3 world, float3 volume, float shellBaseZ,
                     float distance, inout float density)
{
    float3 lightWorld = mad(-cb_vDirectionalLightDirectionWorld, distance, world);
    float weather = tCloudMap.SampleLevel(LinearWrapWrap_s, lightWorld.xy * WEATHER_SCALE, 0);
    if (weather >= cb_clouds.fCloudCoveragesInv)
    {
        float3 lightVolume = volume + cb_clouds.vInvLightDir * distance;
        float noise = tCloudVol.SampleLevel(LinearWrapWrap_s, lightVolume * VOLUME_SCALE, 0);
#if PS_HIGH_SAMPLE
        noise -= 0.025;
#endif
        float boundary = CloudBoundary(weather, lightWorld.z - shellBaseZ);
        if (noise > boundary)
            density += boundary + noise * (1.0 - boundary);
    }
}

struct CloudHit
{
    bool occupied;
    float3 volume;
    float distance;
    float density;
};

CloudHit MarchClouds(float3 worldRay, float noise)
{
    float start = ShellEntryDistance(worldRay);
#if PS_TEMPORAL
    float jitter = frac(cb_clouds.fNoiseProgress + noise);
    start += cb_clouds.fStep * (jitter * min(1.0, acos(worldRay.z))) * 0.95;
    float end = start + cb_clouds.fStep * 20.0;
#else
    float end = start + cb_clouds.fStep * 10.0;
#endif
    float3 rotatedRay = mul(cb_clouds.xInvRotation, worldRay);
    float3 origin = cb_clouds.xInvRotation._m02_m12_m22
        * cb_clouds.fPlanetCameraDistanceZ + cb_clouds.vScroll;
    float shellBaseZ = worldRay.z * start + cb_clouds.vScroll.z;

    CloudHit hit;
    hit.volume = rotatedRay * end + origin;
    hit.density = 0.0;
    hit.occupied = false;
    [loop] for (hit.distance = start; hit.distance < end; hit.distance += cb_clouds.fStep)
    {
        float3 world = worldRay * hit.distance + cb_clouds.vScroll;
        float weather = tCloudMap.SampleLevel(LinearWrapWrap_s, world.xy * WEATHER_SCALE, 0);
        if (weather < cb_clouds.fCloudCoveragesInv)
            continue;

        float3 volume = rotatedRay * hit.distance + origin;
        float cloud = tCloudVol.SampleLevel(LinearWrapWrap_s, volume * VOLUME_SCALE, 0);
        float boundary = CloudBoundary(weather, world.z - shellBaseZ);
#if PS_HIGH_SAMPLE
        float3 detailUv = (volume + cb_clouds.vScroll * 0.45) * 0.00648;
        float detail = tCloudVol.SampleLevel(LinearWrapWrap_s, detailUv, 0);
        cloud -= weather * weather * detail * 0.1;
#endif
        if (cloud < boundary)
            continue;

        // Follow the light from the first occupied point, using eight
        // samples in both modes. The high quality pass jitters the start.
        [unroll] for (int step = 0; step < 8; ++step)
        {
#if PS_HIGH_SAMPLE
            float distance = noise * worldRay.z * 53.3333321 + 20.0 * step;
#else
            // Preserve the final sample's one-ULP offset from 112.
            float distance = (step * (1.0 / 3.0)) * 48.0;
#endif
            AccumulateLight(world, volume, shellBaseZ, distance, hit.density);
        }
        hit.volume = volume;
        hit.occupied = true;
        break;
    }
    return hit;
}

float2 CloudResponse(CloudHit hit, float lightFacing)
{
    float density = hit.density / (hit.occupied ? 8.0 : 0.01);
    float response = 1.21 - exp(-density);
    float forward = max(0.01, (lightFacing * -0.45 + 0.55) * response * 4.0);
    forward *= forward;
    forward *= forward;
    response += min(0.15, forward * 0.25);
    float confidence = hit.occupied ? 1.0 : 0.0;

#if PS_TEMPORAL
    float3 local = hit.volume - cb_clouds.vPrevScroll;
    float3 world = mul(cb_clouds.xPrevRotation, local) + cb_clouds.vPrevPlanetCenter;
    float3 clip = mul(cb_xPrevWorldToViewProjection, float4(world, 1.0)).xyw;
    if (all(abs(clip.xy) < clip.zz))
    {
        float2 uv = (clip.xy / clip.z) * float2(0.5, -0.5) + 0.5;
        uv = min(cb_vPrevUvLimit, cb_vPrevRenderScale * uv);
        if (all(tCache.GatherGreen(LinearClampClamp_s, uv) != 0.0))
        {
            float2 previous = tCache.SampleLevel(LinearClampClamp_s, uv, 0);
            response = lerp(response, previous.x, hit.occupied ? 0.94 : 1.0);
            float rate = max(MIN_CONFIDENCE, 4.0 * cb_fAvgDeltaTime);
            confidence = previous.y + (hit.occupied ? rate : -rate);
        }
    }
#endif
    return float2(response, confidence);
}

float3 ShadeCloud(float3 sky, float lightFacing, float distance, float response, float noise)
{
    float paletteY = max(0.276, cb_clouds.fCloudCoveragesInv);
    paletteY = paletteY * 0.5 + 0.5 - response * 0.5;
    float paletteX = cb_fTimeOfDay + noise * 0.025 - 0.0125;
    float3 palette = tLightColorMap.SampleLevel(LinearWrapClamp_s, float2(paletteX, paletteY), 0);
    float fade = exp(-saturate(distance * (1.0 / 18000.0)));
    palette = lerp(sky, palette, fade);

    float daylight = (1.0 - cb_fTodFactor * cb_fTodFactor) * 1.5 + 1.0;
    float3 directional = saturate(cb_vDirectionalLightColor * daylight);
    float coverage = cb_clouds.fCloudCoveragesInv;
    float limit = coverage * coverage;
    limit = mad(limit * cb_fTodFactor, -0.5, limit);
    float angular = pow(max(0.001, lightFacing * 0.5 + 0.5), cb_fTodFactor * 70.0 + 10.0);
    angular = max(0.0, min(limit, angular));
    float bias = coverage * 0.3 + cb_fTodFactor * coverage * -0.100000009;
    float opacity = pow(max(0.1, (bias - response) + 1.0), 1.5);
    return palette + directional * min(1.0, angular * opacity);
}

CloudPixelOutput mainPS(float4 position : SV_Position, float2 uv : UNSCALED_UV0)
{
    CloudPixelOutput output = (CloudPixelOutput)0;
#if PS_DEPTH_TEST
    if (!HasVisibleCloudPixel(uv))
        return output;
#endif
    float3 viewRay = SkyViewRay(uv);
    float3 worldRay = SkyWorldRay(viewRay);
    float3 sky = SkyColor(viewRay, worldRay, 0.0);
    float fade = CloudHorizonFade(worldRay);
    if (fade >= 1.0)
    {
        output.color = float4(sky, 1.0);
        return output;
    }

#if PS_TEMPORAL
    uint2 noisePixel = uint2(uv * float2(cb_vuViewportSize)) & 63;
    float noise = tScreenNoise.Load(int3(noisePixel, 0));
#else
    float noise = 0.0;
#endif
    CloudHit hit = MarchClouds(worldRay, noise);
    float facing = dot(worldRay, -cb_vDirectionalLightDirectionWorld);
    float2 history = CloudResponse(hit, facing);
    float3 color = ShadeCloud(sky, facing, hit.distance, history.x, noise);
    output.color = float4(lerp(color, sky, fade), history.y);
#if PS_TEMPORAL
    output.history = float2(history.x, max(MIN_CONFIDENCE, history.y));
#else
    output.history = float2(history.x, hit.occupied ? 1.0 : MIN_CONFIDENCE);
#endif
    return output;
}
