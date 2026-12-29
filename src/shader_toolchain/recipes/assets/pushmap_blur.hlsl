// SM_BINDINGS_BEGIN
#include "projection_abi.hlsl"

SamplerState LinearClampClamp : register(s6);
Texture2D<float3> inputPushMap : register(t0);
// SM_BINDINGS_END

float GatherMaximumDepth(float2 uv)
{
    float4 depth = inputPushMap.GatherBlue(LinearClampClamp, uv);
    return max(max(depth.x, depth.y), max(depth.z, depth.w));
}

float2 ReadPush(float2 uv)
{
    return inputPushMap.SampleLevel(LinearClampClamp, uv, 0.0).xy;
}

// Average the four displacements, but keep the closest of all 16 depth texels.
float3 BlurPushMap(float2 uv)
{
    float2 offset = 1.5 * cb_vContainerPixelSize;
    float2 nw = uv - offset;
    float2 ne = uv + float2(offset.x, -offset.y);
    float2 sw = uv + float2(-offset.x, offset.y);
    float2 se = uv + offset;
    float north = max(GatherMaximumDepth(nw), GatherMaximumDepth(ne));
    float south = max(GatherMaximumDepth(sw), GatherMaximumDepth(se));
    float2 sum = ReadPush(nw) + ReadPush(ne) + ReadPush(sw) + ReadPush(se);
    return float3(0.25 * sum, max(north, south));
}
