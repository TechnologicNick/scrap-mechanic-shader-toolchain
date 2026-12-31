#if DEPTH
void mainPS(ImpostorVaryings input)
{
    float3 coord = float3(input.uv, input.layer);
    float2 coverage = taNormalMaterial.SampleLevel(PointClampClamp, coord, 0).xy;
    if (coverage.x + coverage.y < 0.5)
        discard;
}
#else
// The four nearby views span two latitude rings. Jitter their boundaries
// and sample just one tile, keeping texture reads independent of view count.
float ChooseTile(ImpostorVaryings input, float noise)
{
    bool3 next = input.weights < noise * 0.2 + input.uv.xyx;
    float tile = next.x ? input.tiles.x : input.tiles.y;
    tile = next.y ? tile : input.tiles.z;
    if (tile == input.tiles.z)
        tile = next.z ? tile : input.tiles.w;
    return tile;
}

GBuffer mainPS(ImpostorVaryings input)
{
    float4 paint = UnpackPaint(input.paint);
    float noise = tDitherNoise.SampleLevel(PointWrapWrap, input.ditherUv, 0).r;
    if (paint.a < noise)
        discard;

    float tile = ChooseTile(input, noise);
    float3 coord = float3(ImpostorAtlasUv(input.uv, tile), input.layer);
    float4 surface = taNormalMaterial.SampleLevel(LinearClampClamp, coord, 0);
    if (surface.x + surface.y < 0.5)
        discard;

    float s, c;
    sincos(input.rotation, s, c);
    float2x2 rotation = float2x2(c, -s, s, c);
    float3 normal = DecodeOctNormal(surface.xy);
    normal.xy = mul(rotation, normal.xy);
    float4 diffuse = taDif.SampleLevel(LinearClampClamp, coord, 0);

    GBuffer output;
    output.albedoGlow = float4(lerp(paint.rgb, diffuse.rgb, diffuse.a), 0);
    output.viewNormal = EncodeViewNormal(normal);
    output.material = float4(surface.zw, 0, EncodeMaterialTag(MODEL_DEFAULT, 0u));
    return output;
}
#endif
