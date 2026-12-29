static const float INTERSECTION_EPSILON = 0.001;
static const float SEGMENT_EPSILON = 0.0001;
static const float MAX_MARCH_SPAN = 50.0;

struct TemporalHistory
{
    float3 radiance;
    float weight;
};

struct VolumetricRay
{
    float3 viewRay;
    float3 viewDirection;
    float3 worldRay;
    float sceneDepth;
    float jitter;
    float stepSize;
};

struct MarchInterval
{
    float first;
    float lower;
    float stepSize;
};

float3 DecodeVolumetricLightColor(uint packed)
{
    uint3 rgb = uint3(packed >> 24, (packed >> 16) & 255, (packed >> 8) & 255);
    return float3(rgb) / 255.0;
}

float SampleVolumetricDensity(float3 worldPosition)
{
    float3 uv = cb_vVolFogScale * (cb_vVolFogScroll + worldPosition);
    float noise = tNoise.SampleLevel(LinearWrapWrap_s, uv, 0).x;
    float density = frac(cb_fVolFogLoop + noise) - 0.5;
    return cb_fVolFogMaxMul + dot(abs(density.xx), cb_fVolFogMin);
}

float3 EncodeVolumetricHdr(float3 radiance)
{
    float3 encoded = pow(saturate(radiance), cb_hdr.fPow);
    return saturate(cb_hdr.fRangeRcp * (encoded - cb_hdr.fBase));
}

TemporalHistory ReprojectTemporalHistory(float2 uv, float2 ndc, float depth)
{
    TemporalHistory history = (TemporalHistory)0;
    float2 view = cb_vNearFarViewCorner.zw * ndc * depth;
    float3 world = mul(viewToWorld, float4(view, -depth, 1.0)).xyz;
    float4 clip = mul(cb_xPrevWorldToViewProjection, float4(world, 1.0));
    if (all(abs(clip.xy) < clip.w))
    {
        float2 previousNdc = clip.xy / clip.w;
        float2 previousUv = cb_vPrevRenderScale * (previousNdc * float2(0.5, -0.5) + 0.5);
        float previousDepth = tTemporalHzb.SampleLevel(LinearClampClamp_s, previousUv, 2).x;
        float2 previousView = cb_vPrevViewCorner * previousNdc * previousDepth;
        float3 previousWorld = mul(cb_xPrevViewToWorld, float4(previousView, -previousDepth, 1.0)).xyz;

        float3 cameraDelta = viewToWorld._m03_m13_m23 - cb_xPrevViewToWorld._m03_m13_m23;
        float cameraWeight = 1.0 - min(1.0, length(cameraDelta));
        float depthWeight = saturate((depth - 1.0) * 0.2);
        float tolerance = clamp(depth * depth * 0.0025, 0.00001, 2.0);
        float error = min(1.0, length(previousWorld - world) / tolerance);
        float volatility = abs(tVolatile.SampleLevel(LinearClampClamp_s, uv, 0).x);
        history.weight = min(1.0, (cameraWeight * depthWeight - error) + 1.0) * (1.0 - volatility);
        if (history.weight != 0.0)
            history.radiance = tTemporal.SampleLevel(LinearClampClamp_s, previousUv, 0).xyz;
    }
    return history;
}

float SelectVolumetricMarchStep(float quality, float historyWeight)
{
#if defined(PS_SHADER_QUALITY_HIGH)
    float2 steps = quality * float2(0.3, 0.8) + 0.2;
    return lerp(steps.x, steps.y, historyWeight);
#else
    return lerp(quality * 0.6 + 0.2, 1.0, historyWeight);
#endif
}

VolumetricRay BuildVolumetricRay(float2 ndc, uint2 pixel, float depth, float historyWeight)
{
    VolumetricRay ray;
    float noise = tScreenNoise.Load(int3(pixel & 63, 0)).x;
    ray.jitter = frac(cb_fTime * 20.0 + noise);
    float quality = max(cb_fFrameRateScale, saturate(cb_vRenderScale.y * 2.0 - 1.0));
    ray.stepSize = SelectVolumetricMarchStep(quality, historyWeight);
    ray.sceneDepth = depth;
    ray.viewRay = float3(cb_cluster.vViewCorner.xy * ndc, -1.0);
    ray.viewDirection = normalize(ray.viewRay);
    ray.worldRay = mul((float3x3)viewToWorld, ray.viewRay);
    return ray;
}

// Walk back toward the camera. Snap the far end to a quarter-unit world grid
// before jittering the samples so the pattern stays stable as the camera moves.
MarchInterval MarchBounds(VolumetricRay ray, float entry, float span, float nearLimit)
{
    MarchInterval march;
    float halfSpan = 0.5 * span;
    float center = entry + halfSpan;
    march.stepSize = max(ray.stepSize, entry * (1.0 / 75.0));
    float steps = halfSpan < march.stepSize ? 0.0 : halfSpan / march.stepSize;
    march.lower = max(nearLimit, center - march.stepSize * steps);
    float upper = min(center + march.stepSize * steps, min(ray.sceneDepth, march.lower + MAX_MARCH_SPAN));
    float3 camera = viewToWorld._m03_m13_m23;
    float3 snapped = round(4.0 * (camera + ray.worldRay * upper)) * 0.25;
    float phase = dot(camera - snapped, ray.worldRay) - 0.25;
    march.first = -phase - (march.stepSize * ray.jitter) * 0.98;
    return march;
}

float DistanceFalloff(float lightDistance, float inverseRadius, float innerFade, float exponent)
{
    float outerFade = saturate(lightDistance * inverseRadius);
    float outer = 1.0 - pow(max(0.01, outerFade), exponent);
    float inner = pow(max(0.01, 1.0 - innerFade), exponent);
    return outer * inner;
}

float NearFade(float depth)
{
    float fade = saturate((depth - 0.5) * (1.0 / 3.0));
    return fade * fade;
}

float MarchSphere(uint id, VolumetricRay ray, MarchInterval march)
{
    float peak = 0.0;
    for (float t = march.first; t > march.lower; t -= march.stepSize)
    {
        float depth = min(t, ray.sceneDepth);
        float intensity = NearFade(depth) * cb_arrSphere[id].fIntensity;
        if (intensity < INTERSECTION_EPSILON)
            continue;

        float3 offset = cb_arrSphere[id].vPosition - ray.viewRay * depth;
        float distance = length(offset);
        float innerFade = saturate(cb_arrSphere[id].fRcpMinRadius * distance);
        if (innerFade >= 1.0)
            continue;

        float3 world = ray.worldRay * depth + viewToWorld._m03_m13_m23;
        float falloff = DistanceFalloff(distance, cb_arrSphere[id].fRcpMaxRadius,
                                        innerFade, cb_arrSphere[id].fFalloffFactor);
        float sample = intensity * falloff * SampleVolumetricDensity(world);
        peak = max(peak, min(cb_arrSphere[id].fMaxIntensity, sample));
    }
    return peak;
}

float3 IntegrateSphereVolume(uint id, VolumetricRay ray, float3 radiance)
{
    uint flags = cb_arrSphere[id].uColorAndFlags;
    if ((flags & 4) != 0)
        return radiance;

    float projected = dot(-cb_arrSphere[id].vPosition, ray.viewDirection);
    float discriminant = projected * projected - cb_arrSphere[id].fC;
    if (!(discriminant >= INTERSECTION_EPSILON))
        return radiance;

    float root = sqrt(discriminant);
    float entry = (-projected - root) * -ray.viewDirection.z;
    float exit = (-projected + root) * -ray.viewDirection.z;
    if (!(ray.sceneDepth >= entry))
        return radiance;

    float span = exit - entry;
    if (!(span > SEGMENT_EPSILON))
        return radiance;

    float3 color = DecodeVolumetricLightColor(flags);
    MarchInterval march = MarchBounds(ray, entry, span, 0.5);
    float peak = MarchSphere(id, ray, march);
    return max(radiance, color * peak);
}

// A cone's cap replaces any side intersection outside its finite range.
float ClipConeRoot(uint id, float3 direction, float root, float cap)
{
    float3 hit = root * direction - cb_arrCone[id].vPosition;
    float forward = dot(hit, cb_arrCone[id].vForward);
    return forward < INTERSECTION_EPSILON || cb_arrCone[id].fMinRange < forward ? cap : root;
}

float2 IntersectConeVolume(uint id, float3 direction, float rayForward,
                           float a, float halfB, float discriminant)
{
    float root = sqrt(discriminant);
    float denominator = a + a;
    float cap = max(0.0, cb_arrCone[id].fNegProjectedEnd / rayForward);
    float first = ClipConeRoot(id, direction, (-root - halfB * 2.0) / denominator, cap);
    float second = ClipConeRoot(id, direction, (root - halfB * 2.0) / denominator, cap);
    float2 depths = float2(first, second) * -direction.z;
    return float2(min(depths.x, depths.y), max(depths.x, depths.y));
}

float ProjectConeAttenuation(uint id, float3 lightOffset, float distance, float3 world)
{
    float4 clip = mul(cb_arrCone[id].xClip, float4(world, 1.0));
    float3 projected = clip.xyz / clip.w;
    float2 uv = projected.xy * 0.5 + 0.5;
    float3 direction = lightOffset / max(INTERSECTION_EPSILON, distance);
    float cosine = dot(cb_arrCone[id].vForward, -direction);
    float attenuation = saturate(cosine * cb_arrCone[id].fCutoffScale + cb_arrCone[id].fCutoffOffset);

    uint flags = cb_arrCone[id].uColorAndFlags;
    if ((flags & 0xf0) != 0)
    {
        // SM_COVERAGE_CANARY: cone_cookie
        uint cookie = ((flags >> 4) & 15) - 1;
        attenuation *= taCookies.SampleLevel(PointClampClamp_s, float3(uv, cookie), 5).x;
    }
    if (cb_arrCone[id].shadowProps.fScale != 0.0)
    {
        // SM_COVERAGE_CANARY: cone_shadow
        float2 scale = cb_arrCone[id].shadowProps.fScale * float2(cb_cluster.fShadowAtlasAspect, 1.0);
        float2 atlasUv = uv * scale + cb_arrCone[id].shadowProps.vPosition;
        float visibility = tShadowAtlas.SampleCmpLevelZero(
            sShadowSamplerPoint_s, float3(atlasUv, 0), projected.z);
        attenuation *= min(1.0, cb_arrCone[id].shadowProps.fFade + visibility);
    }
    return attenuation;
}

float3 MarchCone(uint id, VolumetricRay ray, MarchInterval march)
{
    float3 color = DecodeVolumetricLightColor(cb_arrCone[id].uColorAndFlags);
    float peak = 0.0;
    for (float t = march.first; t > march.lower; t -= march.stepSize)
    {
        // SM_COVERAGE_CANARY: cone_march
        float depth = min(t, ray.sceneDepth);
        float3 offset = cb_arrCone[id].vPosition - ray.viewRay * depth;
        float along = dot(-offset, cb_arrCone[id].vForward);
        float fade = saturate((along - cb_arrCone[id].fFadeInStart) * cb_arrCone[id].fFadeInRangeRcp);
        float intensity = NearFade(depth) * fade * cb_arrCone[id].fIntensity;
        if (intensity < INTERSECTION_EPSILON)
            continue;

        float distance = length(offset);
        float innerFade = saturate(cb_arrCone[id].fRcpMinRange * distance);
        if (innerFade >= 1.0)
            continue;

        float3 world = ray.worldRay * depth + viewToWorld._m03_m13_m23;
        intensity *= ProjectConeAttenuation(id, offset, distance, world);
        if (intensity <= INTERSECTION_EPSILON)
            continue;

        float falloff = DistanceFalloff(distance, cb_arrCone[id].fRcpMaxRange,
                                        innerFade, cb_arrCone[id].fFalloffFactor);
        float sample = intensity * (SampleVolumetricDensity(world) * falloff);
        peak = max(peak, min(cb_arrCone[id].fMaxIntensity, sample));
    }
    return color * peak;
}

float3 IntegrateConeVolume(uint id, VolumetricRay ray, float3 radiance)
{
    if ((cb_arrCone[id].uColorAndFlags & 4) != 0)
        return radiance;

    float forward = dot(ray.viewDirection, cb_arrCone[id].vForward);
    float3 origin = -cb_arrCone[id].vPosition;
    float projected = cb_arrCone[id].fProjectedForward;
    float cosSquared = cb_arrCone[id].fCutoffCosSqr;
    float a = forward * forward - cosSquared;
    float halfB = forward * projected - cosSquared * dot(ray.viewDirection, origin);
    float c = projected * projected - cosSquared * dot(origin, origin);
    float b = halfB + halfB;
    float discriminant = b * b - (a * c) * 4.0;
    if (!(discriminant >= SEGMENT_EPSILON))
        return radiance;

    float2 hits = IntersectConeVolume(id, ray.viewDirection, forward, a, halfB, discriminant);
    if (!(ray.sceneDepth >= hits.x))
        return radiance;

    float span = hits.y - hits.x;
    if (!(span >= 0.01))
        return radiance;

    // SM_COVERAGE_CANARY: cone_intersection
    MarchInterval march = MarchBounds(ray, hits.x, span, ray.stepSize);
    return max(radiance, MarchCone(id, ray, march));
}

uint TakeBit(inout uint mask)
{
    uint bit = firstbitlow(mask);
    mask ^= 1u << bit;
    return bit;
}

// Each tile contains a header followed by eight sphere words and eight cone words.
// Cone bits start at word 8, so subtract 256 when indexing the separate cone array.
float3 IntegrateClusteredVolumes(uint header, uint firstWord, VolumetricRay ray)
{
    float3 radiance = 0.0;
    uint groups = header & 0xff;
    while (groups)
    {
        uint group = TakeBit(groups);
        uint bits = sbVolumetricIds[firstWord + group];
        while (bits)
        {
            uint id = group * 32 + TakeBit(bits);
            radiance = IntegrateSphereVolume(id, ray, radiance);
        }
    }

    groups = header & 0xff00;
    while (groups)
    {
        uint group = TakeBit(groups);
        uint bits = sbVolumetricIds[firstWord + group];
        while (bits)
        {
            // SM_COVERAGE_CANARY: cone_mask
            uint id = group * 32 + TakeBit(bits) - 256;
            radiance = IntegrateConeVolume(id, ray, radiance);
        }
    }
    return radiance;
}

void mainPS(float4 position : SV_Position0, float2 uv : UV0, float2 screenUv : UNSCALED_UV0,
            out float4 displayTarget : SV_Target0, out float4 historyTarget : SV_Target1)
{
    uint2 tile = uint2(cb_cluster.vVoxelDims.xy * screenUv);
    uint cluster = tile.y * cb_cluster.uClusterWidth + tile.x;
    uint header = sbVolumetricIds[cluster * 17];
    uint2 pixel = uint2(float2(cb_vuViewportSize) * screenUv);
    float depth = tHzb.Load(int3(pixel, 2)).x;
    float2 screen = screenUv * float2(1.0, -1.0) + float2(0.0, 1.0);
    float2 ndc = screen * 2.0 - 1.0;
    TemporalHistory history = ReprojectTemporalHistory(screenUv, ndc, depth);
    float3 radiance = 0.0;
    if (header != 0)
    {
        VolumetricRay ray = BuildVolumetricRay(ndc, pixel, depth, history.weight);
        radiance = IntegrateClusteredVolumes(header, cluster * 17 + 1, ray);
    }

    float blend = lerp(0.8, 0.94, cb_fFrameRateScale) * history.weight;
    float3 resolved = lerp(radiance, history.radiance, blend);
    displayTarget = cb_fVolFogIntensity * float4(EncodeVolumetricHdr(resolved), 1.0);
    historyTarget = float4(resolved, 1.0);
}
