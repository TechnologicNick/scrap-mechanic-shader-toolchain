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
    // The first visible depth sample skips the rest of the 3x3 grid.
    // The unrolled scan increments the row once after setting the sentinel.
    const int visibleRow = 4;
    int y;
    [unroll] for (y = -1; y <= 1; ++y)
    {
        bool found = false;
        [unroll] for (int x = -1; x <= 1; ++x)
        {
            if (found)
                continue;
            // The unsigned clamp also maps negative coordinates to size.
            uint2 pixel = min(size, uint2(center + int2(x, y) * 4));
            float depth = tDepth.Load(int3(pixel, 0));
            float distance = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + depth);
            found = distance >= cb_clouds.fDepthCheckDistance;
            if (found)
                y = visibleRow;
        }
    }
    return y == visibleRow + 1;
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
    float excess = weather - cb_clouds.fCloudCoveragesInv;
    float envelope = 1.0 - weather * fraction * 1.5;
    envelope = max(0.01, 1.17 - pow(abs(envelope), 1.2));
    return 1.0 - min(1.0, excess / envelope);
}

void AccumulateLight(float3 world, float3 volume, float shellBaseZ,
                     float distance, inout float density)
{
    float3 lightWorld = mad(-cb_vDirectionalLightDirectionWorld, distance, world);
    float weather = tCloudMap.SampleLevel(LinearWrapWrap, lightWorld.xy * WEATHER_SCALE, 0);
    if (weather >= cb_clouds.fCloudCoveragesInv)
    {
        float3 lightVolume = volume + cb_clouds.vInvLightDir * distance;
        float noise = tCloudVol.SampleLevel(LinearWrapWrap, lightVolume * VOLUME_SCALE, 0);
        float boundary = CloudBoundary(weather, lightWorld.z - shellBaseZ);
#if PS_HIGH_SAMPLE
        noise -= 0.025;
#endif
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

CloudHit MarchClouds(float3 worldRay, float start, float noise)
{
#if PS_TEMPORAL
    float jitter = frac(cb_clouds.fNoiseProgress + noise);
    start += cb_clouds.fStep * (jitter * min(1.0, acos(worldRay.z))) * 0.95;
    const float steps = 20.0;
#else
    const float steps = 10.0;
#endif
    float3 rotatedRay = mul(cb_clouds.xInvRotation, worldRay);
    float3 origin = cb_clouds.xInvRotation._m02_m12_m22
        * cb_clouds.fPlanetCameraDistanceZ + cb_clouds.vScroll;
    float end = start + cb_clouds.fStep * steps;

    // A miss still reprojects the end of the ray into the history buffer.
    CloudHit hit;
    hit.volume = rotatedRay * end + origin;
    float shellBaseZ = worldRay.z * start + cb_clouds.vScroll.z;

    hit.occupied = false;
    float density = 0.0;
    float travel;
    [loop] for (travel = start; travel < end; travel += cb_clouds.fStep)
    {
        float3 world = worldRay * travel + cb_clouds.vScroll;
        float weather = tCloudMap.SampleLevel(LinearWrapWrap, world.xy * WEATHER_SCALE, 0);
        if (weather < cb_clouds.fCloudCoveragesInv)
            continue;

        float3 volume = rotatedRay * travel + origin;
        float cloud = tCloudVol.SampleLevel(LinearWrapWrap, volume * VOLUME_SCALE, 0);
        float boundary = CloudBoundary(weather, world.z - shellBaseZ);
#if PS_HIGH_SAMPLE
        float3 detailUv = (volume + cb_clouds.vScroll * 0.45) * 0.00648;
        float detail = tCloudVol.SampleLevel(LinearWrapWrap, detailUv, 0);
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
            AccumulateLight(world, volume, shellBaseZ, distance, density);
        }
        hit.volume = volume;
        hit.occupied = true;
        break;
    }
    hit.density = density;
    hit.distance = travel;
    return hit;
}

struct CloudLighting
{
    float response;
    float confidence;
    float lightFacing;
};

CloudLighting CloudResponse(CloudHit hit, float3 worldRay)
{
    CloudLighting lighting;
    lighting.confidence = hit.occupied ? 1.0 : 0.0;
    float density = hit.density / (hit.occupied ? 8.0 : 0.01);
    lighting.response = 1.21 - exp(-density);
    lighting.lightFacing = dot(worldRay, -cb_vDirectionalLightDirectionWorld);
    float forward = max(0.01, (lighting.lightFacing * -0.45 + 0.55) * lighting.response * 4.0);
    forward *= forward;
    forward *= forward;
    lighting.response += min(0.15, forward * 0.25);

#if PS_TEMPORAL
    float3 local = hit.volume - cb_clouds.vPrevScroll;
    float3 world = mul(cb_clouds.xPrevRotation, local) + cb_clouds.vPrevPlanetCenter;
    float3 clip = mul(cb_xPrevWorldToViewProjection, float4(world, 1.0)).xyw;
    if (all(abs(clip.xy) < clip.zz))
    {
        float2 uv = (clip.xy / clip.z) * float2(0.5, -0.5) + 0.5;
        uv = min(cb_vPrevUvLimit, cb_vPrevRenderScale * uv);
        if (all(tCache.GatherGreen(LinearClampClamp, uv) != 0.0))
        {
            float2 previous = tCache.SampleLevel(LinearClampClamp, uv, 0);
            lighting.response = lerp(lighting.response, previous.x, hit.occupied ? 0.94 : 1.0);
            float rate = max(MIN_CONFIDENCE, 4.0 * cb_fAvgDeltaTime);
            lighting.confidence = previous.y + (hit.occupied ? rate : -rate);
        }
    }
#endif
    return lighting;
}

float3 ShadeCloud(float3 sky, CloudLighting lighting, float distance,
                  float noise, float coverageSquared)
{
    float paletteX = cb_fTimeOfDay + noise * 0.025 - 0.0125;
    float paletteY = max(0.276, cb_clouds.fCloudCoveragesInv);
    paletteY = paletteY * 0.5 + 0.5 - lighting.response * 0.5;
    float3 palette = tLightColorMap.SampleLevel(LinearWrapClamp, float2(paletteX, paletteY), 0);
    float fade = exp(-saturate(distance * (1.0 / 18000.0)));
    palette = lerp(sky, palette, fade);

    float daylight = (1.0 - cb_fTodFactor * cb_fTodFactor) * 1.5 + 1.0;
    float3 directional = saturate(cb_vDirectionalLightColor * daylight);
    float coverage = cb_clouds.fCloudCoveragesInv;
    float exponent = cb_fTodFactor * 70.0 + 10.0;
    float limit = mad(coverageSquared * cb_fTodFactor, -0.5, coverageSquared);
    float bias = coverage * 0.3 + cb_fTodFactor * coverage * -0.100000009;
    float angular = pow(max(0.001, lighting.lightFacing * 0.5 + 0.5), exponent);
    angular = max(0.0, min(limit, angular));
    float opacity = pow(max(0.1, (bias - lighting.response) + 1.0), 1.5);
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

    float coverage = cb_clouds.fCloudCoveragesInv;
    float coverageSquared = coverage * coverage;
    float start = ShellEntryDistance(worldRay);
#if PS_TEMPORAL
    uint2 noisePixel = uint2(uv * float2(cb_vuViewportSize)) & 63;
    float noise = tScreenNoise.Load(int3(noisePixel, 0));
#else
    float noise = 0.0;
#endif
    CloudHit hit = MarchClouds(worldRay, start, noise);
    CloudLighting lighting = CloudResponse(hit, worldRay);
    float3 color = ShadeCloud(sky, lighting, hit.distance, noise, coverageSquared);
    output.color = float4(lerp(color, sky, fade), lighting.confidence);
#if PS_TEMPORAL
    output.history = float2(lighting.response, max(MIN_CONFIDENCE, lighting.confidence));
#else
    output.history = float2(lighting.response, hit.occupied ? 1.0 : MIN_CONFIDENCE);
#endif
    return output;
}
