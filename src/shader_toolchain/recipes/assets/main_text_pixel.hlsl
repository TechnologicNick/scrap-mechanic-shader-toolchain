#if PS_ALPHA_CUTOFF
GBuffer commonPS(TextVaryings input)
{
    float coverage = tDif.SampleBias(LinearWrapWrap, input.uv, cb_fMipBias).r;
    if (coverage < 0.5)
        discard;

    GBuffer output;
    output.albedoGlow = float4(input.color.rgb, input.instanceAsg.z * input.color.a);
    output.viewNormal = EncodeViewNormal(normalize(input.normal));
    output.material = float4(input.instanceAsg.xy, 0.0, EncodeMaterialTag(MODEL_DEFAULT, 0u));
    return output;
}
#else
float4 commonPS(TextVaryings input) : SV_Target0
{
    float2 uv = cb_vPrevRenderScale * OverlayUv(input.position.xy);
    TestOverlayDepth(input.position.z, uv);

    float coverage = tDif.SampleBias(LinearWrapWrap, input.uv, cb_fMipBias).r;
    float alpha = input.color.a * coverage;
    if (BehindGeometry(input.position.z, uv, cb_overlay.fDepthOffset))
    {
#if PS_OVERLAY_DEPTH_FADE
        alpha *= cb_overlay.fAlpha;
#else
        discard;
#endif
    }
    return float4(input.color.rgb, alpha);
}
#endif
