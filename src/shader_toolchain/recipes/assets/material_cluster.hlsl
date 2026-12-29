#if SM_CLUSTERED || (PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE && PS_REFLECTION_MULTI)
// Each voxel holds a header followed by 32 bitsets. The four bytes of the
// header describe ambient, point, spot and reflection words respectively.
struct MaterialCluster
{
    uint header;
    uint firstWord;
};

MaterialCluster FindMaterialCluster(MaterialVaryings input)
{
    float2 uv = input.screen.xy * cb_vInvRenderScale;
    float depth = -input.viewPosition.z;
    float slice = depth * cb_cluster.fRcpClusterRange + cb_cluster.fClusterNearBias;
    uint z = (uint)floor(cb_cluster.vVoxelDims.z * (1.0 / rsqrt(slice)));
    uint2 tile = (uint2)(uv * cb_cluster.vVoxelDims.xy);
    uint voxel = tile.y * cb_cluster.uClusterWidth + tile.x;
    voxel += z * cb_cluster.uClusterSliceSize;

    MaterialCluster cluster;
    cluster.header = sbVoxelLightIds[voxel * 33];
    cluster.firstWord = voxel * 33 + 1;
    return cluster;
}

uint TakeBit(inout uint mask)
{
    uint bit = firstbitlow(mask);
    mask ^= 1u << bit;
    return bit;
}
#endif

#if SM_CLUSTERED
struct LocalLighting
{
    float3 strongest;
    float3 additive;
    float highlight;
    float transmitted;
};

#if PS_WATER
void AmbientLights(MaterialCluster cluster, float3 viewPosition, float3 normal, inout LocalLighting lights)
{
    float range = cb_vInverseCameraRange.x * -viewPosition.z;
    float fade = 1.0 - saturate((1.0 / 0.15) * range);
    uint words = cluster.header & 0xffu;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits);
            float3 offset = cb_arrAmbient[id].vPosition - viewPosition;
            float radius = saturate(length(offset) * cb_arrAmbient[id].fRcpRadius);
            float facing = abs(dot(normalize(offset), normal)) * 0.5 + 0.5;
            float r2 = radius * radius;
            float intensity = (1.0 - r2 * r2) * cb_arrAmbient[id].fIntensity * fade;
            float3 color = (facing * intensity) * cb_arrAmbient[id].vColor;
            lights.strongest = max(lights.strongest, color);
        }
    }
}
#endif

void AccumulateLight(MaterialSurface surface, float3 view, float3 direction,
                     float intensity, uint packed, inout LocalLighting lights)
{
    float facing = dot(direction, surface.normal);
#if PS_WATER
    float diffuse = abs(facing) * 0.75 + 0.25;
#elif PS_TRANSMISSION
    float diffuse = max(0.0, facing) * cb_glass.fTransmissionRange + cb_glass.fTransmissionBase;
#else
    float diffuse = abs(facing);
#endif
#if !PS_WATER
    float3 halfVector = normalize(direction + view);
    float alignment = abs(dot(halfVector, surface.normal) * 0.5 + 0.5);
    float exponent = surface.gloss * surface.gloss * 750.0 + 35.0;
    float scale = dot(surface.specular.xx, surface.gloss.xx);
    float peak = saturate(pow(alignment, exponent) * intensity * scale);
    lights.highlight = max(lights.highlight, peak);
    lights.transmitted = max(lights.transmitted, intensity * diffuse);
#endif
    float3 rgb = float3(packed >> 24, (packed >> 16) & 255, (packed >> 8) & 255);
    float3 color = (rgb * diffuse) * intensity / 255.0;
    if (packed & 1u)
        lights.additive += max(0.0, color);
    else
        lights.strongest = max(lights.strongest, color);
}

void PointLights(MaterialCluster cluster, MaterialSurface surface,
                 float3 viewPosition, float3 view, inout LocalLighting lights)
{
    uint words = cluster.header & 0xff00u;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits) - 256;
            float3 offset = cb_arrPoint[id].vPosition - viewPosition;
            float distance = length(offset);
            float3 direction = offset / max(0.001, distance);
            float radius = saturate(distance * cb_arrPoint[id].fRcpRadius);
            float fade = 1.0 - pow(max(0.01, radius), cb_arrPoint[id].fFalloffFactor);
            float intensity = min(cb_arrPoint[id].fMaxIntensity, cb_arrPoint[id].fIntensity * fade);
            AccumulateLight(surface, view, direction, intensity, cb_arrPoint[id].uColor, lights);
        }
    }
}

float2 CookieUv(uint id, float3 position)
{
    float4 clip = mul(cb_arrSpot[id].xClip, float4(position, 1));
    return (clip.xy / clip.w) * 0.5 + 0.5;
}

void SpotLights(MaterialCluster cluster, MaterialSurface surface,
                float3 viewPosition, float3 view, inout LocalLighting lights)
{
    float3 world = mul(viewToWorld, float4(viewPosition, 1)).xyz;
    float3 neighbor = world + ddx_coarse(world) + ddy_coarse(world);
    uint words = cluster.header & 0xff0000u;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits) - 512;
            float3 offset = cb_arrSpot[id].vPosition - viewPosition;
            float distance = length(offset);
            float radius = distance * cb_arrSpot[id].fRcpRange;
            if (radius <= 1.0)
            {
                float3 direction = offset / max(0.001, distance);
                float cone = dot(-direction, cb_arrSpot[id].vForward);
                if (cone > 0.0)
                {
                    uint packed = cb_arrSpot[id].uColor;
                    cone = saturate(cone * cb_arrSpot[id].fCutoffScale + cb_arrSpot[id].fCutoffOffset);
                    if (packed & 0xf0u)
                    {
                        float2 uv = CookieUv(id, world);
                        float2 gradient = uv - CookieUv(id, neighbor);
                        uint layer = ((packed >> 4) & 15u) - 1;
                        cone *= taCookies.SampleGrad(LinearClampClamp_s, float3(uv, layer), gradient.x, gradient.y);
                    }
                    if (cone > 0.0)
                    {
                        float fade = 1.0 - pow(max(0.01, radius), cb_arrSpot[id].fFalloffFactor);
                        float intensity = cb_arrSpot[id].fIntensity * fade * cone;
                        intensity = min(cb_arrSpot[id].fMaxIntensity, intensity);
                        AccumulateLight(surface, view, direction, intensity, packed, lights);
                    }
                }
            }
        }
    }
}

LocalLighting ClusterLights(MaterialVaryings input, MaterialSurface surface,
                            float3 view, LocalLighting lights)
{
    if (-input.viewPosition.z < cb_cluster.fClusterMaxFarTotal)
    {
        MaterialCluster cluster = FindMaterialCluster(input);
#if PS_WATER
        AmbientLights(cluster, input.viewPosition, surface.normal, lights);
#endif
        PointLights(cluster, surface, input.viewPosition, view, lights);
        SpotLights(cluster, surface, input.viewPosition, view, lights);
    }
    return lights;
}
#endif
