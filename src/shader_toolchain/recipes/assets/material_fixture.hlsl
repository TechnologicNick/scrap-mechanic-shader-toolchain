// Feed the exact varying layout of the tested pixel permutation.
// b3 belongs to this test vertex shader alone.
cbuffer Fixture : register(b3) { float4 probe; }

MaterialVaryings harnessVS(uint vertexId : SV_VertexID)
{
    // Alternate winding to exercise both faces, including flipped normals.
    if (probe.x > 0.5 && vertexId != 0)
        vertexId = 3 - vertexId;
    float2 ndc = vertexId == 0 ? float2(-1, -1) :
                 vertexId == 1 ? float2(3, -1) : float2(-1, 3);
    float2 uv = ndc * float2(0.5, -0.5) + 0.5;
    float depth = 0.1 + 0.8 * probe.y;
    float3 view = float3(ndc + 0.2 * probe.xy, -0.5 - 4.0 * probe.z);
#if TERRAIN_WATER
    // Include shallow contact with the shore, distant glints and the
    // transition from detail waves to the low-frequency normal map.
    if (probe.w > 0.5)
        view *= probe.y > 0.5 ? 10.0 : 100.0;
#endif
    MaterialVaryings output;
    output.position = float4(ndc, depth, 1);
#if TRANSFER_VIEW_POSITION
    output.viewPosition = view;
#endif
#if TRANSFER_WORLD_POSITION
    output.worldPosition = view + float3(-0.3, 0.4, 1.0);
#endif
#if TRANSFER_UV0
    output.uv.xy = uv;
#if INDEX_IN_UV0
    output.uv.z = floor(probe.w * 4.0);
#endif
#endif
#if TRANSFER_UV1
    output.detailUv = float2(uv.x + 0.35 * uv.y, 0.6 * uv.y - 0.1 * uv.x);
#endif
#if TRANSFER_OCCLUSION
    output.occlusion = 0.15 + 0.75 * probe.w;
#endif
#if TRANSFER_FILTER
    output.fade = probe.w;
#endif
#if TRANSFER_LASER_MASK
    output.laserMask = probe.z;
#endif
#if TRANSFER_LASER_OFFSET
    output.laserOffset = probe.y - 0.25;
#endif
#if TRANSFER_NORMAL
    output.normal = float3(0.6, 0.0, 0.8);
#endif
#if TRANSFER_TANGENTS
    output.tangent = float3(0.8, 0.0, -0.6);
    output.bitangent = float3(0.0, 1.0, 0.0);
#endif
#if SM_CLUTTER && TRANSFER_COLOR
    output.color = probe.rgb;
#elif TRANSFER_COLOR
    output.color = probe * 0.8 + 0.1;
#endif
#if TRANSFER_ACCENT_COLOR
    output.accentColor = (uint(probe.z * 255.0) << 24) | 0x0053ba87u;
#endif
#if TRANSFER_DITHER
    output.dither = probe.y > 0.5 ? probe.z : 0.0;
    output.noiseUv = uv + probe.zw;
#endif
#if TRANSFER_SCREEN_UV
    output.screen = float3(uv, depth);
#endif
#if TRANSFER_FOG_COLOR
    output.fog = float4(0.1, 0.3, 0.45, probe.x);
#endif
#if TRANSFER_OBJECT_TANGENT
    output.objectTangent = float3(0.8, 0.0, -0.6);
#endif
#if PARALLAX_PLANE || DISCARD_BEHIND_CENTER
    output.planeOrigin = float4(0.4, -0.2, -2.0, probe.y);
#endif
#if TRANSFER_CUTOFF
    output.cutoff = probe.w;
#endif
    return output;
}
