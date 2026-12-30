#if SM_CLUSTERED
struct LocalLighting
{
    float3 strongest;
    float3 additive;
    float highlight;
    float transmitted;
#if PS_REFLECTION_MULTI
    float3 reflection;
#endif
};

// Compute the coarse derivatives once before entering either light loop.
// Each spot cookie projects this same pair of receiver positions.
struct LightReceiver
{
    float3 viewPosition;
    float3 view;
    float3 world;
    float3 neighbor;
};

float LocalDiffuse(MaterialSurface surface, float3 direction)
{
    float facing = dot(direction, surface.normal);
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
    GlassResponse response = PrepareGlassResponse(surface);
    float peak = GlassHighlight(response, surface.normal, view, direction, intensity);
    highlight = max(peak, highlight);
    transmitted = max(diffuse * intensity, transmitted);
#endif
    return color * intensity / 255.0;
}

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
            float3 direction = offset / max(0.001, distance);
            float diffuse = LocalDiffuse(surface, direction);
            float intensity = PointIntensity(id, distance);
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
                    uint packed = cb_arrSpot[id].uColor;
                    cone = saturate(cone * cb_arrSpot[id].fCutoffScale + cb_arrSpot[id].fCutoffOffset);
                    if (packed & 0xf0u)
                    {
                        float2 uv = CookieUv(id, receiver.world);
                        float2 gradient = uv - CookieUv(id, receiver.neighbor);
                        uint layer = ((packed >> 4) & 15u) - 1;
                        cone *= taCookies.SampleGrad(LinearClampClamp, float3(uv, layer), gradient.x, gradient.y);
                    }
                    if (cone > 0.0)
                    {
                        float fade = 1.0 - pow(max(0.01, radius), cb_arrSpot[id].fFalloffFactor);
                        float intensity = cb_arrSpot[id].fIntensity * fade * cone;
                        intensity = min(cb_arrSpot[id].fMaxIntensity, intensity);
                        float diffuse = LocalDiffuse(surface, direction);
                        float3 color = LocalLightColor(surface, receiver.view, direction, diffuse,
                                                       intensity, packed, highlight, transmitted);
                        BlendLocalLight(packed, color, strongest, additive);
                    }
                }
            }
        }
    }
}

LocalLighting ClusterLights(MaterialVaryings input, MaterialSurface surface,
                            float3 view, float depth, LocalLighting lights)
{
    if (depth < cb_cluster.fClusterMaxFarTotal)
    {
        LightReceiver receiver;
        receiver.viewPosition = input.viewPosition;
        receiver.view = view;
        float3 world = mul(viewToWorld, float4(input.viewPosition, 1)).xyz;
        receiver.world = world;
        receiver.neighbor = world + ddx_coarse(world) + ddy_coarse(world);
        MaterialCluster cluster = FindMaterialCluster(input, depth);
#if PS_WATER
        AmbientLights(cluster, input.viewPosition, surface.normal, depth, lights.strongest);
#endif
        lights.additive = PointLights(cluster, surface, receiver,
                                      lights.transmitted, lights.strongest, lights.highlight);
        SpotLights(cluster, surface, receiver, lights.transmitted,
                   lights.strongest, lights.additive, lights.highlight);
#if PS_REFLECTION_MULTI
        lights.reflection = SampleMaterialProbes(cluster, input.viewPosition,
                                                 reflect(-view, surface.normal), surface.gloss);
#endif
    }
    return lights;
}
#endif
