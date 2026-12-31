struct TerrainBlend
{
#if PARALLAX
    float displacement;
    float coverage;
#endif
    float3 albedo;
    float3 normal;
    float3 material;
    float weight;
};

// The two VP channels index separate four-entry ramps. Each midpoint
// splits the ramp into two independently interpolated pairs.
void PaletteSurface(uint id, float2 uv, out float3 albedo, out float3 material)
{
    uint layer = cb_materialSet.arrSurfaces[id].uVpIndex;
    float2 sample = taNormalVp.SampleLevel(LinearWrapWrap, float3(uv, layer), cb_fMipBias);
    float2 midpoint = cb_materialSet.arrSurfaces[id].vVpMidPoints;
    bool2 high = sample > midpoint;
    float2 upper = float2(high);
    float2 width = high ? cb_materialSet.arrSurfaces[id].vVpInvMidPoints : midpoint;
    uint2 base = uint2(high) * 2;
    float2 t = saturate((sample - midpoint * upper) / width);
    float3 diffuse = lerp(cb_materialSet.arrSurfaces[id].arrVpDiffuse[base.x].rgb,
                          cb_materialSet.arrSurfaces[id].arrVpDiffuse[base.x + 1].rgb, t.x);
    material = lerp(cb_materialSet.arrSurfaces[id].arrVpMaterial[base.y].xzy,
                    cb_materialSet.arrSurfaces[id].arrVpMaterial[base.y + 1].xzy, t.y);
    float4 overlay = lerp(cb_materialSet.arrSurfaces[id].arrVpOverlay[base.y],
                          cb_materialSet.arrSurfaces[id].arrVpOverlay[base.y + 1], t.y);
    albedo = lerp(diffuse, overlay.rgb, overlay.a);
}

float3 TerrainNormal(uint id, float2 uv, float3 tangent, float3 bitangent, float3 normal)
{
    uint layer = cb_materialSet.arrSurfaces[id].uNormalIndex;
    float2 xy = taNormalVp.SampleLevel(LinearWrapWrap, float3(uv, layer), cb_fMipBias);
    xy = xy * (508.0 / 255.0) - 1.0;
    float z = sqrt(max(0.0, 1.0 - dot(xy, xy)));
    return normalize(tangent * xy.x + bitangent * xy.y + normal * z);
}

void SampleTerrain(uint id, float2 coord, float amount, float projectionWeight, bool palette,
                   float3 tangent, float3 bitangent, float3 ray,
                   TerrainProjection p, inout TerrainBlend result)
{
    float square = abs(amount) * abs(amount);
    float sixthPower = square * (square * square);
    float2 uv = coord * cb_materialSet.arrSurfaces[id].vUvScale + cb_materialSet.arrSurfaces[id].vUvOffset;
#if PARALLAX
    float displacement = 0.0;
    float response = 0.0;
    if (p.distance < 100.0)
    {
        float3 hit = TraceHeight(id, ray, amount, projectionWeight, p.distance, p.fade, uv);
        response = pow(saturate(hit.z + 1.0), cb_materialSet.arrSurfaces[id].fBlendStrength);
        uv = hit.xy;
        displacement = -hit.z;
    }
    float weight = sixthPower * max(1.0, response) + amount * cb_materialSet.arrSurfaces[id].fBlendOffset;
    weight += amount * response;
#else
    float weight = sixthPower + amount * cb_materialSet.arrSurfaces[id].fBlendOffset;
#endif

    float3 albedo, material;
    if (palette)
    {
        PaletteSurface(id, uv, albedo, material);
        result.albedo += albedo * weight;
        result.material += material * weight;
    }
    else
    {
        uint diffuse = cb_materialSet.arrSurfaces[id].uDiffuseIndex;
        uint asg = cb_materialSet.arrSurfaces[id].uAsgIndex;
        albedo = taDiffuseAsg.SampleLevel(LinearWrapWrap, float3(uv, diffuse), cb_fMipBias).rgb;
        result.albedo += albedo * weight;
        material = taDiffuseAsg.SampleLevel(LinearWrapWrap, float3(uv, asg), cb_fMipBias).yzw;
        result.material += material * weight;
    }
    result.normal += TerrainNormal(id, uv, tangent, bitangent, p.normal) * weight;
#if PARALLAX
    // Depth is weighted by projected coverage, before the color blend curve.
    result.displacement += displacement * amount;
    result.coverage += amount;
#endif
    result.weight += weight;
}

void BlendSurface(uint id, float amount, TerrainProjection p, inout TerrainBlend result)
{
    uint flags = cb_materialSet.arrSurfaces[id].uFeatureFlags;
    bool top = (flags & 1u) != 0;
    bool palette = (flags & 2u) != 0;
    float3 tangent = top ? p.topTangent : p.wallTangent;
    float3 bitangent = top ? p.topBitangent : p.wallBitangent;
#if PARALLAX
    float3 ray = top ? p.topRay : p.wallRay;
#else
    float3 ray = 0;
#endif
    float4 projection = top ? p.top : p.wall;
    SampleTerrain(id, projection.xy, amount * projection.z, projection.z,
                  palette, tangent, bitangent, ray, p, result);
    if (projection.w > 0.0)
        SampleTerrain(id, p.otherWall, amount * p.wall.w, projection.w,
                      palette, tangent, bitangent, ray, p, result);
}
