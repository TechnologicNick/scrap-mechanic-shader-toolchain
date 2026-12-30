// Exact declaration recovered from DXBC reflection.
cbuffer CB_PROJECTION : register(b5)
{
  float4x4 cb_xViewToProjection;
  float4x4 projectionToView;
  float4x4 worldToView;
  float4x4 viewToWorld;
  float4x4 worldToViewProjection;
  float4x4 viewToReflection;
  float4x4 cb_xWorldToReflection;
  float4x4 cb_xPrevViewToProjection;
  float4x4 cb_xPrevProjectionToView;
  float4x4 cb_xPrevWorldToView;
  float4x4 cb_xPrevViewToWorld;
  float4x4 cb_xPrevWorldToViewProjection;
  float2 cb_vPrevViewCorner;
  float2 cb_vPrevViewTranslate;
  float4 cb_vNearFarViewCorner;
  float2 cb_vViewTranslate;
  float2 cb_vInverseCameraRange;
  uint2 cb_vuViewportSize;
  float2 cb_vContainerPixelSize;
  float2 cb_vPixelSizeMipUp;
  float2 cb_vPixelSizeMipDown;
  float2 cb_vRenderScale;
  float2 cb_vInvRenderScale;
  float2 cb_vUvLimit;
  float2 cb_vUvLimitMipUp;
  float2 cb_vUvLimitMipDown;
  float2 cb_vPrevUvLimit;
  float2 cb_vPrevRenderScale;
  float2 cb_vPrevInvRenderScale;
  float2 cb_vTargetSize;
  float2 cb_vPrevTargetSize;
  uint2 cb_vuTargetSize;
  uint2 cb_vuPrevTargetSize;
  float cb_fProjectionScale;
  float cb_fViewportAspect;
  float cb_fMipBias;
  float cb_f720To4K;
  float2 cb_vDownScaleing;
  float2 cb_vViewToScreenScale;
  float cb_fRenderScaleStability;
  float3 __padd123;
}
