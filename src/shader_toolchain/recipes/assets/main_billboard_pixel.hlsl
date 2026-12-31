float4 commonPS(BillboardVaryings input) : SV_Target0
{
    float2 unscaledScreenUv = OverlayUv(input.position.xy);
    float2 screenUv = cb_vPrevRenderScale * unscaledScreenUv;
    TestOverlayDepth(input.position.z, screenUv);
    float4 color = DecodeTint(input.packedColor);

#if defined(PS_SOLID_COLOR)
    if (color.a < 0.5)
        discard;
    return float4(color.rgb * color.rgb, color.a);
#else
    float4 diffuse = taDiffuse.Sample(LinearClampClamp, input.texcoord);

#if defined(PS_BLUR)
    float alphaMask = taAlphaMask.Sample(LinearClampClamp, input.texcoord.xy);
#else
    float alphaMask = diffuse.a;
#endif
    if (alphaMask < 0.5)
        discard;

#if defined(PS_BLUR)
    float tintedAlpha = diffuse.a * color.a;
    float blend = diffuse.a < 0.5 ? tintedAlpha : diffuse.a;
    float3 background = tBlur.SampleLevel(LinearClampClamp, unscaledScreenUv, 0).rgb;
#if defined(PS_BLUR_COLOR)
    background *= color.rgb;
#endif
    background *= 0.5;
    float3 foreground = diffuse.xzy * color.rgb;
    float3 rgb = lerp(background, foreground, blend);
#else
    float3 rgb = diffuse.rgb * color.rgb;
#endif

#if defined(PS_OVERLAY_DEPTH_FADE)
    bool occluded = BehindGeometry(input.position.z, screenUv, input.depthOffset);
    if (occluded)
        alphaMask *= input.alphaScale;
#endif
    return float4(rgb, alphaMask * color.a);
#endif
}
