float4 DecodeColor(uint packedColor)
{
    return float4(
        float(packedColor & 255u),
        float((packedColor >> 8) & 255u),
        float((packedColor >> 16) & 255u),
        float(packedColor >> 24)) * 0.00392156886;
}

float4 commonPS(BillboardVaryings input) : SV_Target0
{
    float2 unscaledScreenUv = OverlayUv(input.position.xy);
    float2 screenUv = cb_vPrevRenderScale * unscaledScreenUv;
    TestOverlayDepth(input.position.z, screenUv);
    uint packedColor = input.packedColor;
    float4 color = DecodeColor(packedColor);

#if defined(PS_SOLID_COLOR)
    if (float(packedColor >> 24) < 127.499992)
        discard;
    return float4(color.rgb * color.rgb, color.a);
#else
    float4 diffuse = taDiffuse.Sample(LinearClampClamp_s, input.texcoord);

#if defined(PS_BLUR)
    float alphaMask = taAlphaMask.Sample(LinearClampClamp_s, input.texcoord.xy);
    if (alphaMask < 0.5)
        discard;

    float blend = diffuse.a < 0.5 ? diffuse.a * color.a : diffuse.a;
    float3 background = tBlur.SampleLevel(LinearClampClamp_s, unscaledScreenUv, 0).rgb;
#if defined(PS_BLUR_COLOR)
    background *= color.rgb;
#endif
    background *= 0.5;
    float3 foreground = diffuse.xzy * color.rgb;
    float3 rgb = lerp(background, foreground, blend);
#if defined(PS_OVERLAY_DEPTH_FADE)
    bool occluded = BehindGeometry(input.position.z, screenUv, input.depthOffset);
    float alpha = (occluded ? input.alphaScale * alphaMask : alphaMask) * color.a;
#else
    float alpha = alphaMask * color.a;
#endif
    return float4(rgb, alpha);
#else
    if (diffuse.a < 0.5)
        discard;
    float3 colorBytes = float3(
        float(packedColor & 255u),
        float((packedColor >> 8) & 255u),
        float((packedColor >> 16) & 255u));
    float3 rgb = (diffuse.rgb * colorBytes) * 0.00392156886;
#if defined(PS_OVERLAY_DEPTH_FADE)
    bool occluded = BehindGeometry(input.position.z, screenUv, input.depthOffset);
    float alpha = (occluded ? input.alphaScale * diffuse.a : diffuse.a) * color.a;
#else
    float alpha = (diffuse.a * float(packedColor >> 24)) * 0.00392156886;
#endif
    return float4(rgb, alpha);
#endif
#endif
}
