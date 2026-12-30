#if SM_BLOCK
// Blocks always pass their texture layer through UV0.
#define INDEX_IN_UV0 1
#endif

// The vertex and pixel stages share this interface.
struct MaterialVaryings
{
    float4 position : SV_Position;
#if TRANSFER_VIEW_POSITION && !SM_CLUTTER
    float3 viewPosition : VIEW_POSITION;
#endif
#if TRANSFER_WORLD_POSITION
    float3 worldPosition : WORLD_POSITION;
#endif
#if TRANSFER_UV0
#if INDEX_IN_UV0
    float3 uv : UV0;
#else
    float2 uv : UV0;
#endif
#endif
#if TRANSFER_UV1
    // Both UV sets fit in one register.
    float2 detailUv : UV1;
#endif
#if TRANSFER_OCCLUSION
    float occlusion : OCCLUSION;
#endif
#if TRANSFER_FILTER
    float fade : FILTER;
#endif
#if SM_CLUTTER && TRANSFER_COLOR
    nointerpolation float3 color : COLOR0;
#endif
#if TRANSFER_LASER_MASK
    float laserMask : LASER_MASK;
#endif
#if TRANSFER_LASER_OFFSET
    float laserOffset : LASER_OFFSET;
#endif
#if TRANSFER_NORMAL
    float3 normal : NORMAL;
#endif
#if TRANSFER_TANGENTS
    float3 tangent : TANGENT;
    float3 bitangent : BITANGENT;
#endif
#if SM_CLUTTER && TRANSFER_VIEW_POSITION
    float3 viewPosition : VIEW_POSITION;
#endif
#if TRANSFER_COLOR && !SM_CLUTTER
    float4 color : VERTEXCOLOR;
#endif
#if TRANSFER_ACCENT_COLOR
    // The engine spells this semantic ACCSENTCOLOR.
    nointerpolation uint accentColor : ACCSENTCOLOR;
#endif
#if TRANSFER_DITHER
    nointerpolation float dither : DITHER;
    noperspective centroid float2 noiseUv : NOISE_UV;
#endif
#if TRANSFER_SCREEN_UV
    noperspective centroid float3 screen : SCREEN_UV;
#endif
#if TRANSFER_FOG_COLOR
    float4 fog : FOG_COLOR;
#endif
#if TRANSFER_OBJECT_TANGENT
    float3 objectTangent : OBJECT_TANGENT;
#endif
#if PARALLAX_PLANE || DISCARD_BEHIND_CENTER
    nointerpolation float4 planeOrigin : PLANE_VIEW_POS;
#endif
#if TRANSFER_CUTOFF
    nointerpolation float cutoff : CUTOFF;
#endif
#if PIXEL_SHADER && !SM_CLUTTER && !PS_PERM_DEPTH && !PS_PERM_PICKING && !PS_CONNECT_OVERLAY
    uint frontFace : SV_IsFrontFace;
#endif
};

// Convert clip space to viewport UV and depth before applying dynamic resolution.
float3 ProjectViewport(float4 clipPosition)
{
    float3 ndc = clipPosition.xyz / clipPosition.w;
    return mad(ndc, float3(0.5, -0.5, 1.0), float3(0.5, 0.5, 0.0));
}

#if (VERTEX_SHADER && TRANSFER_SCREEN_UV) || (PIXEL_SHADER && TERRAIN_WATER && (PS_PERM_TRANSPARANT_SURFACE || PS_PERM_TRANSPARANT_BEHIND))
float3 ProjectScreenUv(float4 clipPosition)
{
    float3 screen = ProjectViewport(clipPosition);
    return float3(screen.xy * cb_vRenderScale, screen.z);
}
#endif
