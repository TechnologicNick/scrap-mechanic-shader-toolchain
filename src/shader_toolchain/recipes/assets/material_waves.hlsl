#if TERRAIN_WATER
// The patch scrolls with the water simulation. A second, larger patch has
// transposed coordinates so the two wave patterns cross at right angles.
float3 WaveNormal(float2 uv)
{
    float2 xy = tWaterNormal.SampleBias(LinearWrapWrap_s, uv, cb_fMipBias) * 2.0 - 1.0;
    return normalize(float3(xy, 1.0 - abs(xy.x) - abs(xy.y)));
}

float3 WaveToView(MaterialVaryings input, float3 wave)
{
    float3x3 basis = float3x3(normalize(input.tangent), normalize(input.bitangent),
                               normalize(input.normal));
    return normalize(mul(wave, basis));
}

#if SM_REFLECTION_PASS
float3 WaterReflectionNormal(MaterialVaryings input)
{
    float2 uv = (cb_vWaterScroll + input.worldPosition.xy) / cb_fWaterMapPatchSize;
    float3 wave = WaveNormal(uv);
    float fade = min(1.0, length(input.viewPosition) * 0.01);
    wave.z = (wave.z + fade + 2.0) * (fade * 3.0 + 2.0);
    return WaveToView(input, normalize(wave));
}
#else
struct WaterWaves
{
    float3 fine;
    float3 broad;
    float3 combined;
    float3 normal;
};

WaterWaves ReadWaves(MaterialVaryings input, float2 fade)
{
    float2 uv = (cb_vWaterScroll + input.worldPosition.xy) / cb_fWaterMapPatchSize;
    float height = abs(input.worldPosition.z - viewToWorld._m23);
    float3 fine = WaveNormal(uv);
    float3 broad = WaveNormal(uv.yx * 0.1);
    fine.z = (fine.z + fade.x + 4.0) * (fade.x * 4.0 + 1.0);
    broad.z = (broad.z + 1.0) * (min(1.0, height * 0.01) * -5.0 + 8.0);
    WaterWaves waves;
    waves.fine = normalize(fine);
    waves.broad = normalize(broad);
    waves.combined = normalize(lerp(waves.fine, waves.broad, fade.y * 0.75 + 0.25));
    waves.normal = WaveToView(input, waves.combined);
    return waves;
}
#endif
#endif
