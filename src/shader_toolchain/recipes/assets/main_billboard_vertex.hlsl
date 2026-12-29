#include "include/post_fxaa_abi.hlsl"

#if defined(VS_TRANSFORM_BUFFER)
#include "include/billboard_transforms_abi.hlsl"
#endif

struct BillboardVertexOutput
{
    float4 position : SV_Position0;
    float3 texcoord : TEXCOORD0;
    float alphaScale : TEXCOORD1;
    uint packedColor : COLOR0;
    float depthOffset : TEXCOORD2;
    float minimumSize : TEXCOORD3;
    float3 viewPosition : VIEW_POSITION0;
};

float3 CameraFacingOffset(float3 center, float2 dimensions, float2 corner)
{
    float3 toCamera = normalize(viewToWorld._m03_m13_m23 - center);
    float3 right = normalize(cross(toCamera, float3(0, 0, -1)));
    float3 up = cross(toCamera, right);
    return right * (corner.x * dimensions.x) + up * (corner.y * dimensions.y);
}

BillboardVertexOutput mainVS(
    float4 centerAndLayer : POSITION0,
    float4 centerData : CD0,
    float3 dimensionsAndTransform : CD1,
    float2 depthData : CD2,
    float2 pixelOffset : CD3,
    uint packedColor : COLOR0,
    uint vertexId : SV_VertexID0)
{
    static const float4 quad[6] =
    {
        float4(1.0, 1.0, 0.5, 0.5),
        float4(0.0, 0.0, -0.5, -0.5),
        float4(0.0, 1.0, -0.5, 0.5),
        float4(1.0, 0.0, 0.5, -0.5),
        float4(0.0, 0.0, -0.5, -0.5),
        float4(1.0, 1.0, 0.5, 0.5),
    };

    float4 vertex = quad[vertexId];
    BillboardVertexOutput output;
    output.texcoord = float3(vertex.xy, centerData.w);
    output.alphaScale = depthData.x;
    output.packedColor = packedColor;
    output.depthOffset = depthData.y;
    output.minimumSize = min(dimensionsAndTransform.x, dimensionsAndTransform.y);

#if defined(VS_CLIP_SPACE)
    float2 corner = (vertex.zw + pixelOffset) * dimensionsAndTransform.xy;
    float4 anchor = mul(worldToViewProjection, float4(centerData.xyz, 1.0));
    float2 pixelSize = 2.0 * cb_vInvRenderScale * cb_vContainerPixelSize * anchor.w;
    float2 snapped = floor((anchor.xy + corner * pixelSize) / pixelSize) * pixelSize;
    output.position = float4(snapped, anchor.zw);
    output.viewPosition = mul(worldToView, float4(centerData.xyz, 1.0)).xyz;
#else
    float3 center = centerData.xyz;
#if defined(VS_TRANSFORM_BUFFER)
    uint transformIndex = uint(dimensionsAndTransform.z);
    center = mul(transformArray[transformIndex], float4(center, 1.0)).xyz;
#endif
    center += CameraFacingOffset(center, dimensionsAndTransform.xy, vertex.zw);
    float4 viewPosition = mul(worldToView, float4(center, 1.0));
    output.viewPosition = viewPosition.xyz;
    output.position = mul(cb_xViewToProjection, viewPosition);
#endif

#if defined(VS_OVERLAY_DEPTH_OFFSET)
    // Project the shifted depth separately so the original clip W and
    // screen-space extent survive the offset.
    float3 shiftedPosition = output.viewPosition;
    shiftedPosition.z += depthData.x * depthData.y;
    float2 shiftedDepth = mul(cb_xViewToProjection, float4(shiftedPosition, 1.0)).zw;
    output.position.z = output.position.w * (shiftedDepth.x / shiftedDepth.y);
#endif
    return output;
}
