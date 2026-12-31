GBuffer mainPS(ClutterBillboard input)
{
    float3 uv = float3(input.uv, input.layer);
    float4 diffuse = taDiffuse.Sample(LinearClampClamp, uv);
    if (diffuse.a < 0.2)
        discard;

    GBuffer output;
    output.albedoGlow = float4(diffuse.rgb * input.tint, 0);
    float3 normal = normalize(input.viewNormal);
    output.material = float4(0.07, 0.28, saturate(input.occlusion), EncodeMaterialTag(MODEL_CLUTTER, 0u));
    output.viewNormal = EncodeViewNormal(normal);
    return output;
}
