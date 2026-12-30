#if TERRAIN_WATER
// The patch scrolls with the water simulation. A second, larger patch has
// transposed coordinates so the two wave patterns cross at right angles.
float3 WaveNormal(float2 uv)
{
    float2 xy = tWaterNormal.SampleBias(LinearWrapWrap, uv, cb_fMipBias) * 2.0 - 1.0;
    return normalize(float3(xy, 1.0 - abs(xy.x) - abs(xy.y)));
}

float3 WaveToView(MaterialVaryings input, float3 wave, float3 normal)
{
    float3x3 basis = float3x3(normalize(input.tangent), normalize(input.bitangent), normal);
    return normalize(mul(transpose(basis), wave));
}

#if SM_REFLECTION_PASS
float3 WaterReflectionNormal(MaterialVaryings input)
{
    float2 uv = (cb_vWaterScroll + input.worldPosition.xy) / cb_fWaterMapPatchSize;
    float3 wave = WaveNormal(uv);
    float fade = min(1.0, length(input.viewPosition) * 0.01);
    wave.z = (wave.z + fade + 2.0) * (fade * 3.0 + 2.0);
    return WaveToView(input, normalize(wave), normalize(input.normal));
}
#else
struct WaterView
{
    float depth;
    float normalizedDepth;
    float distance;
    float4 fade;
    float3 toEye;
    float nDotL;
    float nDotV;
    float3 reflectionRay;
};

struct WaterWaves
{
    float3 fine;
    float3 broad;
    float3 combined;
    float3 normal;
};

WaterWaves ReadWaves(MaterialVaryings input, float distance, out float4 fade)
{
    float3 normal = normalize(input.normal);
    float2 uv = (cb_vWaterScroll + input.worldPosition.xy) / cb_fWaterMapPatchSize;
    float3 fine = WaveNormal(uv);
    float3 broad = WaveNormal(uv.yx * 0.1);
    // Distance ramps for wave detail, horizon reflection, bed tint and sun glint.
    fade = min(1.0, distance * float4(0.01, 0.001, 0.002, 0.0005));
    WaterWaves waves;
    fine.z = (fine.z + fade.x + 4.0) * (fade.x * 4.0 + 1.0);
    waves.fine = normalize(fine);
    broad.z += 1.0;
    float height = abs(input.worldPosition.z - viewToWorld._m23);
    broad.z *= min(1.0, height * 0.01) * -5.0 + 8.0;
    waves.broad = normalize(broad);
    waves.combined = normalize(lerp(waves.fine, waves.broad, fade.y * 0.75 + 0.25));
    waves.normal = WaveToView(input, waves.combined, normal);
    return waves;
}
#endif
#endif
