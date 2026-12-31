// SM_BINDINGS_BEGIN
cbuffer CB_PARAMS : register(b0)
{
    struct
    {
        float fIndex;
        float fMipLevel;
        float2 __padd0;
    } cb_param;
}

#if defined(PS_OCTAHEDRAL)
SamplerState PointMirrorMirror : register(s2);
SamplerState LinearMirrorMirror : register(s11);
#if defined(PS_ARRAY)
Texture2DArray<float4> taOctahedral : register(t0);
#else
Texture2D<float4> tOctahedral : register(t0);
#endif
#else
SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
#if defined(PS_ARRAY)
TextureCubeArray<float4> taCubes : register(t0);
#else
TextureCube<float4> tCubes : register(t0);
#endif
#endif
// SM_BINDINGS_END

#include "include/luminance.hlsl"
#include "include/material_ground_normal.hlsl"
#include "include/probe_frame.hlsl"
#include "include/probe_uv.hlsl"

float4 SampleProbe(float3 direction, bool linearFilter)
{
    direction = ProbeTextureDirection(direction);
#if defined(PS_OCTAHEDRAL)
    float2 uv = ProbeUv(direction);
    SamplerState probeSampler = linearFilter ? LinearMirrorMirror : PointMirrorMirror;
#if defined(PS_ARRAY)
    return taOctahedral.SampleLevel(probeSampler, float3(uv, cb_param.fIndex), 0.0);
#else
    return tOctahedral.SampleLevel(probeSampler, uv, 0.0);
#endif
#else
    SamplerState probeSampler = linearFilter ? LinearClampClamp : PointClampClamp;
#if defined(PS_ARRAY)
    return taCubes.SampleLevel(probeSampler, float4(direction, cb_param.fIndex), 0.0);
#else
    return tCubes.SampleLevel(probeSampler, direction, 0.0);
#endif
#endif
}

float SampleWeight(float4 sampleValue, float accumulatedDistance)
{
    float luminance = Luminance(sampleValue.rgb);
    float luminanceCubed = luminance * (luminance * luminance);
    // The game weights each tap using the sum from the preceding taps.
    float distanceFade = saturate(accumulatedDistance * (1.0 / 128.0));
    distanceFade = 1.0 - distanceFade * distanceFade;
    float highlight = 25.0 * (luminanceCubed * distanceFade);
    return 1.0 + (highlight + distanceFade);
}

float4 FilterProbe(float3 normal, float roughness)
{
    const uint sampleCount = 32;
    ProbeFrame frame = BuildHemisphereBasis(normal);

    const float minAngle = PROBE_PI / 128.0;
    const float maxAngle = PROBE_PI / 8.0;
    float roughnessCosine = cos(lerp(minAngle, maxAngle, roughness * roughness));
    float totalWeight = 0.0;
    float accumulatedDistance = 0.0;
    float3 accumulatedColor = 0.0;

    [unroll]
    for (uint sampleIndex = 0; sampleIndex < sampleCount; ++sampleIndex)
    {
        float radius = sqrt((sampleIndex + 0.5) / sampleCount);
        float sampleCosine = lerp(roughnessCosine, 1.0, radius);
        float sampleSine = sqrt(1.0 - sampleCosine * sampleCosine);
        float angle = GOLDEN_ANGLE * float(sampleIndex);
        float3 sampleDirection = HemisphereDirection(frame, angle, sampleSine, sampleCosine);
        float4 sampleValue = SampleProbe(sampleDirection, true);
        float distance = DecodeProbeDepth(sampleValue.a);
        float weight = SampleWeight(sampleValue, accumulatedDistance);
        totalWeight += weight;
        accumulatedDistance += distance * weight;
        accumulatedColor += sampleValue.rgb * weight;
    }

    float normalization = max(0.001, totalWeight);
    return float4(accumulatedColor / normalization,
                  EncodeProbeDepth(accumulatedDistance / normalization));
}

float4 mainPS(float4 position : SV_Position0, float2 uv : UNSCALED_UV0)
    : SV_Target0
{
    float3 normal = DecodeOctNormal(uv);
    float roughness = saturate(0.25 * cb_param.fMipLevel);
    float4 color;
    if (roughness == 0.0)
        color = SampleProbe(normal, false);
    else
        color = FilterProbe(normal, roughness);
    return color;
}
