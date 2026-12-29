#include "include/post_fxaa_abi.hlsl"

struct TextVertexOutput
{
    float4 position : SV_Position0;
#if defined(TRANSFER_COLOR)
    float3 viewPosition : VIEW_POSITION0;
    float2 uv : UV0;
    float3 normal : NORMAL0;
    float4 color : VERTEXCOLOR0;
    float3 instanceAsg : INSTANCE_ASG0;
#else
    float2 uv : UV0;
#endif
};

TextVertexOutput mainVS(
    float2 glyphPosition : POSITION0,
    float2 uv : UV0,
    float4 localToWorld0 : LTW0,
    float4 localToWorld1 : LTW1,
    float4 localToWorld2 : LTW2,
    float4 color : COLOR0,
    float4 instanceAsg : ASG0,
    float3 offset : OFFSET0,
    float scale : SCALE0)
{
    TextVertexOutput output;
    output.uv = uv;

    // Transform the glyph plane once, preserving the placement of its X/Z
    // axes even when the displayed quad is snapped to screen pixels.
    float4x4 localToWorld = float4x4(
        localToWorld0, localToWorld1, localToWorld2, float4(0, 0, 0, 1));
    float4x4 localToView = mul(worldToView, localToWorld);
    float3 glyph = float3(glyphPosition.x, 0.0, glyphPosition.y);

#if defined(VS_CLIP_SPACE)
    float3 translation = localToWorld._m03_m13_m23;
    float4 anchor = mul(worldToViewProjection, float4(translation, 1.0));
    float2 pixelSize = 2.0 * cb_vContainerPixelSize * anchor.w;
    float2 displaced = anchor.xy + (glyphPosition + offset.xz) * pixelSize * scale;
    displaced = floor(displaced / pixelSize) * pixelSize;
#if defined(VS_OVERLAY_INFINITE)
    output.position = float4(displaced, saturate(anchor.z), anchor.w);
#else
    output.position = float4(displaced, anchor.zw);
#endif
    float4 viewPosition = mul(localToView, float4(glyph, 1.0));
#else
    float4 viewPosition = mul(localToView, float4(glyph + offset, 1.0));
    output.position = mul(cb_xViewToProjection, viewPosition);
#endif

#if defined(TRANSFER_COLOR)
    output.viewPosition = viewPosition.xyz;
    output.normal = -localToView._m01_m11_m21;
    output.color = color.wzyx;
    output.instanceAsg = instanceAsg.xyz;
#endif
    return output;
}
