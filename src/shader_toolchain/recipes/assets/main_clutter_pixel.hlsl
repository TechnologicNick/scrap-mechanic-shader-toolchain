// Ground clutter always uses the diffuse alpha for coverage, even with ASG.
float4 ClutterDiffuse(float2 uv)
{
    float4 color = tDiffuse.SampleBias(LinearClampClamp, uv, cb_fMipBias);
#if PS_ALPHA_CUTOFF
    if (color.a < 0.2)
        discard;
#endif
    return color;
}

#if PS_PERM_DEPTH
void commonPS(MaterialVaryings input)
{
    ClutterDiffuse(input.uv);
#if TRANSFER_FILTER
    uint2 pixel = uint2(input.position.xy) & 63;
    float noise = tDitherNoise.Load(int3(pixel, 0));
    if (noise < min(0.7, input.fade))
        discard;
#endif
}
#elif PS_PERM_GBUFFER
GBuffer commonPS(MaterialVaryings input)
{
    float3 normal = MaterialNormal(input);
#if SM_CAP_UV
    float2 capUv = MaterialCapUv(normal, normalize(-input.viewPosition));
#endif
#if PS_MAT_CAP_DIF
    float3 diffuse = ClutterDiffuse(capUv).rgb;
#else
    float3 diffuse = ClutterDiffuse(input.uv).rgb;
#endif
    diffuse *= input.color;
#if PS_ASG_TEX
    float4 asg = tAsg.SampleBias(LinearClampClamp, input.uv, cb_fMipBias);
#else
    float4 asg = float4(1, 0.28, 0, 0.07);
#endif
    float4 color = float4(diffuse, asg.b);
#if PS_LIGHT_CAP || PS_LIGHT_CAP_MASKED
    float4 cap = tLightCap.SampleBias(LinearClampClamp, capUv, cb_fMipBias);
    // Keep the original glow as an additive term in both cap variants.
#if PS_LIGHT_CAP_MASKED
    color = lerp(float4(color.rgb, 0), cap, cap.a * color.a);
#else
    color = lerp(color, cap, cap.a);
#endif
    color.a += asg.b;
#endif

    GBuffer output;
    output.albedoGlow = color;
#if PS_MATERIAL_FOILAGED
    output.material = float4(asg.ag, saturate(input.occlusion), EncodeMaterialTag(MODEL_CLUTTER, 0u));
#else
    output.material = float4(asg.ag, 0, EncodeMaterialTag(MODEL_DEFAULT, 0u));
#endif
    output.viewNormal = EncodeViewNormal(normal);
    return output;
}
#endif
