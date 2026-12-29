// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"
#include "include/perframe_abi.hlsl"

cbuffer CB_PARAMS : register(b0)
{
    struct
    {
        float2 vPrevUvOffset;
        float fPrevZ;
        float fMaxDepth;
        float fMaxDepthRcp;
        float fDt;
        float2 _padding;
    } cb_params : packoffset(c0);
}

SamplerState PointClampClamp_s : register(s1);
SamplerState LinearClampClamp_s : register(s6);
Texture2D<float> tDepth : register(t0);
Texture2D<float3> tPrevPushMap : register(t1);
// SM_BINDINGS_END

float MaximumGatheredDepth(float2 uv)
{
    float4 gathered = tDepth.Gather(LinearClampClamp_s, uv);
    return max(max(gathered.x, gathered.y), max(gathered.z, gathered.w));
}

// Five samples on a ring of radius four texels. The second and last
// Y magnitudes differ in the sixth decimal place in the compiled shader.
static const float2 DIRECTIONS[5] = {
    float2( 1.000000,  0.000000),
    float2( 0.309017,  0.951057),
    float2(-0.809017,  0.587785),
    float2(-0.809017, -0.587785),
    float2( 0.309017, -0.951056)
};

float2 DepthGradient(float2 uv, float centerDepth)
{
    float2 gradient = 0.0;
    [unroll]
    for (uint tap = 0; tap < 5; ++tap)
    {
        float2 direction = DIRECTIONS[tap];
        float2 sampleUv = uv + cb_vContainerPixelSize * (4.0 * direction);
        float delta = abs(MaximumGatheredDepth(sampleUv) - centerDepth);
        gradient += direction * delta;
    }
    return gradient;
}

float3 mainPS(
    float4 position : SV_Position,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0
) : SV_Target0
{
    float centerDepth = tDepth.SampleLevel(PointClampClamp_s, uv, 0.0).r;
    float2 gradient = DepthGradient(uv, centerDepth);
    float outputDepth = centerDepth;
    float2 previousUv = uv + cb_params.vPrevUvOffset;
    bool previousUvValid = all(previousUv > 0.0) && all(previousUv < 1.0);
    if (previousUvValid)
    {
        float3 previous = tPrevPushMap.SampleLevel(
            PointClampClamp_s, previousUv, 0.0
        );
        float2 previousDirection = previous.xy * 2.0 - 1.0;
        bool missingCurrentDepth = centerDepth == 0.0;
        // Without a current depth sample the old displacement decays toward rest.
        float decay = 0.2 * cb_fAvgDeltaTime;
        float2 decayedDirection = 0.0;
        if (dot(previousDirection, previousDirection) > decay * decay)
        {
            decayedDirection = previousDirection - decay * sign(previousDirection);
        }
        if (missingCurrentDepth)
        {
            previousDirection = decayedDirection;
        }

        float previousWorldDepth = (1.0 - previous.z) * cb_params.fMaxDepth
            + cb_params.fPrevZ - viewToWorld._m23;
        previousWorldDepth = min(
            cb_params.fMaxDepth, max(0.0, previousWorldDepth)
        );
        float encodedPreviousDepth = 1.0
            - previousWorldDepth * cb_params.fMaxDepthRcp;
        outputDepth = max(encodedPreviousDepth, centerDepth);
        gradient = previousDirection
            + gradient * (missingCurrentDepth ? 0.5 : 0.0);
    }

    gradient = min(1.0, max(-1.0, gradient));
    return float3(gradient * 0.5 + 0.5, outputDepth);
}
