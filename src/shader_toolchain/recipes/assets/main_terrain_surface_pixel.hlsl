struct SurfaceLayer
{
    float4 diffuse;
    float3 asg;
    float2 normal;
};

SurfaceLayer ReadLayer(float2 worldUv, uint index)
{
    float3 uv = float3(worldUv, index);
    SurfaceLayer layer;
#if SM_EDITOR_TERRAIN_SURFACE
    layer.diffuse = taDif.Sample(LinearWrapWrap, uv);
    layer.asg = taAsg.Sample(LinearWrapWrap, uv).yzw;
    layer.normal = taNor.Sample(LinearWrapWrap, uv).xy;
#else
    layer.diffuse = taDif.SampleBias(LinearWrapWrap, uv, cb_fMipBias);
    layer.asg = taAsg.SampleBias(LinearWrapWrap, uv, cb_fMipBias).yzw;
    layer.normal = taNor.SampleBias(LinearWrapWrap, uv, cb_fMipBias).xy;
#endif
    return layer;
}

float3 SurfaceNormal(TerrainSurface input, float2 encoded)
{
    float2 xy = encoded * (508.0 / 255.0) - 1.0;
    float z = sqrt(max(1.0 - dot(xy, xy), 0.0));
    float3 mapped = normalize(input.tangent) * xy.x + normalize(input.bitangent) * xy.y;
    return normalize(normalize(input.normal) * z + mapped);
}

GBuffer mainPS(TerrainSurface input)
{
    PaintedLayer layers[3];
    SelectPaintedLayers(input, layers);

    // Slice 8 is the unpainted ground. Diffuse alpha controls the coverage
    // of all three maps, including the base layer.
    SurfaceLayer base = ReadLayer(input.worldUv, 8);
    float coverage = min(base.diffuse.a * 2.0, 1.0);
    float3 diffuse = coverage * base.diffuse.rgb;
    float3 asg = coverage * base.asg;
    float2 normal = coverage * base.normal;
    [unroll]
    for (uint i = 0; i < 3; ++i)
    {
        float weight = layers[i].weight;
        if (weight > 0.0)
        {
            SurfaceLayer paint = ReadLayer(input.worldUv, layers[i].index);
            float alpha = min(1.0, (weight * paint.diffuse.a) * 2.0);
            diffuse = lerp(diffuse, paint.diffuse.rgb, alpha);
            asg = lerp(asg, paint.asg, alpha);
            normal = lerp(normal, paint.normal, alpha);
        }
    }

    GBuffer output;
    output.albedoGlow = float4((diffuse * input.color.rgb) * 1.3, asg.y);
    output.viewNormal = EncodeViewNormal(SurfaceNormal(input, normal));
    output.material = float4(asg.zx, 0, EncodeMaterialTag(MODEL_DEFAULT, 0u));
    return output;
}
