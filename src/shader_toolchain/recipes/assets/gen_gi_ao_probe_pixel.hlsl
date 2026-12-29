// SM_BINDINGS_BEGIN
#include "include/perframe_abi.hlsl"

cbuffer CB_PARAMS : register(b0)
{
    struct
    {
        float fIndex;
        float3 _padding;
    } cb_param : packoffset(c0);
}

SamplerState PointClampClamp_s : register(s1);
TextureCubeArray<float4> taCubes : register(t0);
// SM_BINDINGS_END

struct ProbeResult
{
    float4 irradianceAndOcclusion : SV_Target0;
    float ambientOcclusion : SV_Target1;
};

#include "include/probe_frame.hlsl"

ProbeResult mainPS(
    float4 position : SV_Position,
    float2 uv : UNSCALED_UV0
)
{
    float3 normal = DecodeProbeDirection(uv);
    float3 tangent;
    float3 bitangent;
    BuildHemisphereBasis(normal, tangent, bitangent);

    float minimumColorScale = cb_fTodFactor * 0.5 + 0.5;
    float maximumColorScale = (cb_fTodFactor * 2.0 + 4.0) * 0.5 + 4.5;
    float colorScaleRange = maximumColorScale - minimumColorScale;
    float minimumSampleWeight = cb_fTodFactor * cb_fTodFactor * -0.5 + 0.5;
    float3 weightedColorSum = 0.0;
    float weightedOcclusionSum = 0.0;
    float sampleWeightSum = 0.0;
    float occlusionSum = 0.0;

    [loop]
    for (int sampleIndex = 0; sampleIndex < 1024; ++sampleIndex)
    {
        float angle = 2.39996314 * float(sampleIndex);
        float cosine = sqrt((float(sampleIndex) + 0.5) * (1.0 / 1024.0));
        float radial = sqrt(1.0 - (float(sampleIndex) + 0.5) / 1024.0);
        float sineAngle;
        float cosineAngle;
        sincos(angle, sineAngle, cosineAngle);
        float3 tangentContribution = tangent * (cosineAngle * radial)
            + bitangent * (sineAngle * radial);
        float3 sampleDirection = mad(normal, cosine, tangentContribution);
        sampleDirection = normalize(sampleDirection);

        float4 sample = taCubes.SampleLevel(
            PointClampClamp_s,
            float4(sampleDirection, cb_param.fIndex),
            0.0
        );
        float colorVariation = dot(
            abs(sample.rgb - sample.gbr),
            float3(0.333333343, 0.333333343, 0.333333343)
        );
        colorVariation = min(1.0, colorVariation * 1.33333337);
        float3 scaledColor = sample.rgb
            * (minimumColorScale + colorVariation * colorScaleRange);

        float encodedOcclusion = sample.a * sample.a * 127.5 + 0.5;
        float openness = 1.0 - min(1.0, encodedOcclusion * 0.0078125);
        weightedOcclusionSum += encodedOcclusion * openness;
        float sampleWeight = max(openness * openness, minimumSampleWeight);
        sampleWeightSum += sampleWeight;
        weightedColorSum += scaledColor * sampleWeight;
        occlusionSum += encodedOcclusion;
    }

    float3 irradiance = weightedColorSum * (1.0 / 1024.0);
    float weightedOcclusion = weightedOcclusionSum / sampleWeightSum;
    float2 accumulatedOcclusion = saturate(
        float2(0.000122070312, 0.0000305175781) * occlusionSum
    );
    float colorVisibility = 1.0
        - (1.0 - accumulatedOcclusion.x) * (1.0 - accumulatedOcclusion.x);

    ProbeResult output;
    output.ambientOcclusion = 1.0 - accumulatedOcclusion.y;
    output.irradianceAndOcclusion.rgb = irradiance * colorVisibility * 0.5;
    output.irradianceAndOcclusion.a = sqrt(
        (weightedOcclusion - 0.5) * 0.00784313772
    );
    return output;
}
