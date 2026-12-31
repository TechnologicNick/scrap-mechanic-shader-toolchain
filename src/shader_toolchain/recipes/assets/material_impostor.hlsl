#if PS_PERM_IMPOSTOR
struct Impostor
{
    float4 color : SV_Target0;
    float4 normalResponse : SV_Target1;
};

// Decode the surface before baking the atlas tint. The two response
// components stored beside the normal are specular intensity and gloss.
float2 ReadImpostor(MaterialVaryings input, out float3 normal, out float4 diffuse)
{
#if PS_ASG_TEX
    float4 asg = ReadAsg(input);
    float2 response = asg.ag;
#if PS_ALPHA_CUTOFF
    if (asg.r < 0.5)
        discard;
#endif
#elif PS_AGS_TEX && !PS_GBUFFER_BLEND
    float2 response = tAgs.SampleBias(LinearWrapWrap, input.uv.xy, cb_fMipBias).bg;
#else
    float2 response = 0.0;
#endif
#if TRANSFER_CUTOFF
    DissolveDistance(input);
#endif
    float3 view = normalize(-input.viewPosition);
    normal = MaterialNormal(input);
#if PS_MAT_CAP_DIF || PS_MAT_CAP_MASKED_GLOW
    float2 capUv = MaterialCapUv(normal, view);
#endif
#if PS_NO_DIF_TEX
    diffuse = 0.0;
#elif PS_MAT_CAP_DIF && !PS_FBDRF_DIF
    diffuse = SampleDiffuse(input, capUv);
#else
    diffuse = ReadDiffuse(input, normal, view);
#endif
#if PS_ALPHA_CUTOFF && !PS_ASG_TEX
    if (diffuse.a < 0.5)
        discard;
#endif
#if PS_MAT_CAP_MASKED_GLOW
    float3 cap = tMatCap.Sample(LinearClampClamp, capUv).rgb;
    diffuse.rgb = lerp(diffuse.rgb, cap, asg.b);
#endif
#if SM_GRUNGE
    response = GrungeResponse(response, GrungeMask(input.worldPosition));
#endif
#if PS_MATERIAL_METAL && PS_METAL_REMAP_GLOSS_REFLECT
    response = RemapMetalResponse(response);
#endif
    return response;
}

Impostor BakeImpostor(MaterialVaryings input)
{
    float3 normal;
    float4 diffuse;
    float2 response = ReadImpostor(input, normal, diffuse);

    // The atlas can store untinted texels for later recoloring or bake an
    // object color now. Decals keep the blend factor in either case.
    bool bakeColor = uBakeColor == 1;
    float3 paint = UnpackPaint(uColor).rgb;
#if PS_NO_COLOR_BLEND
    float4 baked = float4(paint, 1.0);
#if !PS_GBUFFER_BLEND
    diffuse.a = 0.0;
#endif
#else
    float4 baked = float4(lerp(paint, diffuse.rgb, diffuse.a), 1.0);
#endif
    Impostor output;
#if PS_GBUFFER_BLEND
    output.color.rgb = bakeColor ? baked.rgb : diffuse.rgb;
    output.color.a = diffuse.a;
#else
    output.color = bakeColor ? baked : diffuse;
#endif
    output.normalResponse = float4(EncodeViewNormal(normal), response);
    return output;
}
#endif
