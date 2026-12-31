// SM_BINDINGS_BEGIN
#include "include/perframe_abi.hlsl"

cbuffer CB_PARAMS : register(b0)
{
    struct
    {
        float fIndex;
        float3 __padd0;
    } cb_param;
}

SamplerState PointClampClamp : register(s1);
TextureCubeArray<float4> taCubes : register(t0);
// SM_BINDINGS_END

struct ProbeResult
{
    float4 irradianceAndOcclusion : SV_Target0;
    float ambientOcclusion : SV_Target1;
};

#include "include/material_ground_normal.hlsl"
#include "include/probe_frame.hlsl"
#include "include/probe_uv.hlsl"

ProbeResult mainPS(
    float4 position : SV_Position,
    float2 uv : UNSCALED_UV0
)
{
    const int sampleCount = 1024;
    float3 normal = DecodeOctNormal(uv);
    ProbeFrame frame = BuildHemisphereBasis(normal);

    float maximumColorScale = (cb_fTodFactor * 2.0 + 4.0) * 0.5 + 4.5;
    float minimumColorScale = cb_fTodFactor * 0.5 + 0.5;
    float colorScaleRange = maximumColorScale - minimumColorScale;
    float minimumSampleWeight = cb_fTodFactor * cb_fTodFactor * -0.5 + 0.5;
    float3 weightedColorSum = 0.0;
    float weightedOcclusionSum = 0.0;
    float sampleWeightSum = 0.0;
    float occlusionSum = 0.0;

    [loop]
    for (int sampleIndex = 0; sampleIndex < sampleCount; ++sampleIndex)
    {
        float angle = GOLDEN_ANGLE * float(sampleIndex);
        float fraction = (float(sampleIndex) + 0.5) / sampleCount;
        float cosine = sqrt(fraction);
        float radial = sqrt(1.0 - fraction);
        float3 sampleDirection = HemisphereDirection(frame, angle, radial, cosine);

        float4 sample = taCubes.SampleLevel(
            PointClampClamp,
            float4(ProbeTextureDirection(sampleDirection), cb_param.fIndex),
            0.0
        );
        float colorVariation = dot(
            abs(sample.rgb - sample.gbr),
            1.0 / 3.0
        );
        colorVariation = min(1.0, colorVariation * (4.0 / 3.0));
        float3 scaledColor = sample.rgb
            * (minimumColorScale + colorVariation * colorScaleRange);

        float distance = DecodeProbeDepth(sample.a);
        float openness = 1.0 - min(1.0, distance * (1.0 / 128.0));
        weightedOcclusionSum += distance * openness;
        float sampleWeight = max(openness * openness, minimumSampleWeight);
        sampleWeightSum += sampleWeight;
        weightedColorSum += scaledColor * sampleWeight;
        occlusionSum += distance;
    }

    float3 irradiance = weightedColorSum * (1.0 / sampleCount);
    float weightedOcclusion = weightedOcclusionSum / sampleWeightSum;
    float2 accumulatedOcclusion = saturate(
        float2(1.0 / 8192.0, 1.0 / 32768.0) * occlusionSum
    );
    float colorVisibility = 1.0
        - (1.0 - accumulatedOcclusion.x) * (1.0 - accumulatedOcclusion.x);

    ProbeResult output;
    output.ambientOcclusion = 1.0 - accumulatedOcclusion.y;
    output.irradianceAndOcclusion.rgb = irradiance * colorVisibility * 0.5;
    output.irradianceAndOcclusion.a = EncodeProbeDepth(weightedOcclusion);
    return output;
}
