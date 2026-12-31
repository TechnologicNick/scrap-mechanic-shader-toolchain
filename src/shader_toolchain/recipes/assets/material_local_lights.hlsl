#if SM_CLUSTERED
// Compute the coarse derivatives once before entering either light loop.
// Each spot cookie projects this same pair of receiver positions.
struct LightReceiver
{
    float3 viewPosition;
    float3 view;
    float3 world;
    float3 neighbor;
};

float LocalDiffuse(float facing)
{
#if PS_WATER
    float diffuse = abs(facing) * 0.75 + 0.25;
#elif PS_TRANSMISSION
    float diffuse = max(0.0, facing) * cb_glass.fTransmissionRange + cb_glass.fTransmissionBase;
#else
    float diffuse = abs(facing);
#endif
    return diffuse;
}

float3 LocalLightColor(MaterialSurface surface, float3 view, float3 direction,
                       float diffuse, float intensity, uint packed,
                       inout float highlight, inout float transmitted)
{
    float3 color = ScaleLightBytes(packed, diffuse);
#if !PS_WATER
    GlassResponse response = PrepareGlassResponse(surface.response);
    float peak = GlassHighlight(response, surface.normal, view, direction, intensity);
    highlight = max(peak, highlight);
    transmitted = max(diffuse * intensity, transmitted);
#endif
    return color * intensity / 255.0;
}

// Water only needs diffuse light. It computes the radius and facing early and
// flattens the final cookie test. Glass defers the work for its specular branch.
float3 PointLights(MaterialCluster cluster, MaterialSurface surface, LightReceiver receiver,
                   inout float transmitted, inout float3 strongest, inout float highlight)
{
    float3 additive = 0.0;
    uint words = cluster.header & 0xff00u;
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits) - 256;
            float3 offset = cb_arrPoint[id].vPosition - receiver.viewPosition;
            float distance = length(offset);
#if PS_WATER
            float radius = saturate(distance * cb_arrPoint[id].fRcpRadius);
#endif
            float3 direction = offset / max(0.001, distance);
            float diffuse = LocalDiffuse(dot(direction, surface.normal));
#if !PS_WATER
            float radius = saturate(distance * cb_arrPoint[id].fRcpRadius);
#endif
            float intensity = PointIntensity(id, radius);
            uint packed = cb_arrPoint[id].uColor;
            float3 color = LocalLightColor(surface, receiver.view, direction, diffuse,
                                           intensity, packed, highlight, transmitted);
            BlendLocalLight(packed, color, strongest, additive);
        }
    }
    return additive;
}

float2 CookieUv(uint id, float3 position)
{
    float4 clip = mul(cb_arrSpot[id].xClip, float4(position, 1));
    return (clip.xy / clip.w) * 0.5 + 0.5;
}

void SpotLights(MaterialCluster cluster, MaterialSurface surface, LightReceiver receiver,
                inout float transmitted, inout float3 strongest,
                inout float3 additive, inout float highlight)
{
    uint words = cluster.header & 0xff0000u;
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits) - 512;
            float3 offset = cb_arrSpot[id].vPosition - receiver.viewPosition;
            float distance = length(offset);
            float radius = distance * cb_arrSpot[id].fRcpRange;
            if (radius <= 1.0)
            {
                float3 direction = offset / max(0.001, distance);
                float cone = dot(-direction, cb_arrSpot[id].vForward);
                if (cone > 0.0)
                {
#if PS_WATER
                    float facing = dot(direction, surface.normal);
#endif
                    uint packed = cb_arrSpot[id].uColor;
                    cone = saturate(cone * cb_arrSpot[id].fCutoffScale + cb_arrSpot[id].fCutoffOffset);
                    if (packed & 0xf0u)
                    {
                        float2 uv = CookieUv(id, receiver.world);
                        float2 gradient = uv - CookieUv(id, receiver.neighbor);
                        uint layer = ((packed >> 4) & 15u) - 1;
                        cone *= taCookies.SampleGrad(LinearClampClamp, float3(uv, layer), gradient.x, gradient.y);
                    }
#if PS_WATER
                    [flatten]
#endif
                    if (cone > 0.0)
                    {
                        float fade = 1.0 - pow(max(0.01, radius), cb_arrSpot[id].fFalloffFactor);
                        float intensity = cb_arrSpot[id].fIntensity * fade * cone;
                        intensity = min(cb_arrSpot[id].fMaxIntensity, intensity);
#if !PS_WATER
                        float facing = dot(direction, surface.normal);
#endif
                        float diffuse = LocalDiffuse(facing);
                        float3 color = LocalLightColor(surface, receiver.view, direction, diffuse,
                                                       intensity, packed, highlight, transmitted);
                        BlendLocalLight(packed, color, strongest, additive);
                    }
                }
            }
        }
    }
}

// Outside the grid the surface keeps its sunlight and has no local probe.
bool InLightGrid(float viewDepth)
{
    return viewDepth < cb_cluster.fClusterMaxFarTotal;
}

// Reflections use the same voxel as the local lights. The caller applies
// its material's specular response to the returned probe radiance.
float3 AccumulateClusterLights(MaterialVaryings input, MaterialSurface surface, float3 view,
                               float depth, float normalizedDepth, inout MaterialLighting lights)
{
    LightReceiver receiver;
    receiver.viewPosition = input.viewPosition;
    receiver.view = view;
#if PS_WATER && PS_REFLECTION_MULTI
    // Water prepares reflection and ambient lighting together. Glass
    // computes the same ray after its point and spot highlights.
    ProbeRay ray = MaterialProbeRay(reflect(-view, surface.normal), 1.0 - surface.response.gloss);
#endif
    float3 world = mul(viewToWorld, float4(input.viewPosition, 1)).xyz;
    receiver.world = world;
#if !PS_WATER && PS_REFLECTION_MULTI
    float roughness = 1.0 - surface.response.gloss;
#endif
    receiver.neighbor = world + ddx_coarse(world) + ddy_coarse(world);
#if PS_WATER
    float fade = AmbientFade(normalizedDepth);
#endif
    MaterialCluster cluster = FindMaterialCluster(input, depth);
#if PS_WATER
    uint ambientWords = AmbientWordMask(cluster);
    AmbientLights(cluster, ambientWords, input.viewPosition, surface.normal, fade, lights.strongest);
#endif
    lights.additive = PointLights(cluster, surface, receiver,
                                  lights.transmitted, lights.strongest, lights.highlight);
    SpotLights(cluster, surface, receiver, lights.transmitted,
               lights.strongest, lights.additive, lights.highlight);
#if PS_REFLECTION_MULTI
#if !PS_WATER
    ProbeRay ray = MaterialProbeRay(reflect(-view, surface.normal), roughness);
#endif
    return GatherClusterProbes(cluster, world, ray.direction, ray.roughness, 0.0).reflection;
#else
    return 0.0;
#endif
}
#endif
