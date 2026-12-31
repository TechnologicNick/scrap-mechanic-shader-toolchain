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
    float3 normal = normalize(input.normal);
    float3 tangent = normalize(input.tangent);
    float3 bitangent = normalize(input.bitangent);
    float2 xy = encoded * (508.0 / 255.0) - 1.0;
    float z = sqrt(max(1.0 - dot(xy, xy), 0.0));
    float3 mapped = tangent * xy.x + bitangent * xy.y;
    return normalize(normal * z + mapped);
}

void BlendGround(TerrainSurface input, out float3 diffuse, out float3 asg, out float2 normal)
{
    PaintedLayers layers;
    SelectPaintedLayers(input, layers);

    // Slice 8 is the unpainted ground. Diffuse alpha controls the coverage
    // of all three maps, including the base layer.
    SurfaceLayer base = ReadLayer(input.worldUv, 8);
    float coverage = min(base.diffuse.a * 2.0, 1.0);
    diffuse = coverage * base.diffuse.rgb;
    asg = coverage * base.asg;
    normal = coverage * base.normal;
    [unroll]
    for (uint i = 0; i < 3; ++i)
    {
        float weight = layers.weight[i];
        if (weight > 0.0)
        {
            SurfaceLayer paint = ReadLayer(input.worldUv, layers.index[i]);
            float alpha = min(1.0, (weight * paint.diffuse.a) * 2.0);
            diffuse = lerp(diffuse, paint.diffuse.rgb, alpha);
            asg = lerp(asg, paint.asg, alpha);
            normal = lerp(normal, paint.normal, alpha);
        }
    }
}

GBuffer mainPS(TerrainSurface input)
{
    float3 diffuse;
    float3 asg;
    float2 normal;
    BlendGround(input, diffuse, asg, normal);

    // ASG.y carries glow. Pack specular before gloss in the material target.
    float2 response = asg.xz;
    float3 viewNormal = SurfaceNormal(input, normal);
    float4 color = float4(diffuse, asg.y);
    color.rgb *= input.color.rgb;
    color.rgb *= 1.3;

    GBuffer output;
    output.viewNormal = EncodeViewNormal(viewNormal);
    output.albedoGlow = color;
    output.material = float4(response.yx, 0, EncodeMaterialTag(MODEL_DEFAULT, 0u));
    return output;
}
