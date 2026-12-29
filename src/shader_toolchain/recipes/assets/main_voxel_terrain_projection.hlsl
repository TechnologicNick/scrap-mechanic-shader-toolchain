// Vertical surfaces wrap around the chunk. Even octants use a single
// projection. Odd octants interpolate across a corner between two axes.
static const float2 wallAxes[9] = {
    float2(0, 1), float2(0, 0), float2(-1, 0), float2(0, 0), float2(0, -1),
    float2(0, 0), float2(1, 0), float2(0, 0), float2(0, 1)
};

uint WallOctant(float2 n)
{
    uint east = n.y >= 0.0 ? (n.x < n.y ? 1 : 0) : (n.x < -n.y ? 6 : 7);
    uint west = n.y >= 0.0 ? (-n.x < n.y ? 2 : 3) : (n.y < n.x ? 5 : 4);
    return n.x >= 0.0 ? east : west;
}

struct TerrainProjection
{
    float3 normal;
    float3 wallTangent;
    float3 wallBitangent;
    float3 topTangent;
    float3 topBitangent;
    float4 wall; // Primary UV followed by the two projection weights.
    float2 otherWall;
    float4 top;
    float edge;
#if PARALLAX
    float3 wallRay;
    float3 topRay;
    float fade;
    float distance;
#endif
};

#if PARALLAX
// Bias grazing rays towards the normal. Keep the two projections separate:
// their tangent planes share only the interpolated terrain normal.
float3 ParallaxRay(float3 eye, float3 tangent, float3 bitangent, float3 normal, float edge)
{
    float3 ray = normalize(float3(dot(tangent, eye), dot(bitangent, eye), dot(normal, eye)));
    float grazing = 1.0 - abs(ray.z);
    grazing *= grazing;
    grazing *= grazing;
    grazing *= grazing;
    ray.z = lerp(grazing * -0.6 + 1.0, ray.z, 1.0 - max(0.0, edge));
    ray = normalize(ray);
    return ray / ray.z;
}
#endif

TerrainProjection ProjectTerrain(TerrainVaryings input)
{
    TerrainProjection p;
    float3 n = normalize(input.normal);
    float side = sign(n.z);
    p.normal = n;
    p.wallTangent = cross(n, float3(0, 0, -1));
    p.wallBitangent = cross(n, p.wallTangent);
    p.topTangent = cross(n, float3(0, -side, 0));
    p.topBitangent = cross(n, p.topTangent) * side;
    p.edge = input.edge * 2.0 - 1.0;

    uint octant = WallOctant(n.xy);
    bool corner = (octant & 1u) == 1u;
    uint primary = octant + uint(corner);
    uint secondary = (octant + 8 - uint(corner)) & 7u;
    float slope = corner ? min(abs(n.x), abs(n.y)) / max(abs(n.x), abs(n.y)) : 0.0;
    float sharp = saturate((slope - 0.75) * 4.0);
    float blend = lerp(sharp * sharp, slope, saturate(abs(p.edge) - 0.25));
    p.wall = float4(dot(input.world.xy, wallAxes[primary]), input.world.z, 1.0 - blend, blend);
    p.otherWall = float2(dot(input.world.xy, wallAxes[secondary]), input.world.z);
    p.top = float4(input.world.xy, abs(n.z) * abs(n.z), 0);
#if PARALLAX
    float3 eye = normalize(viewToWorld._m03_m13_m23 - input.world);
    p.wallRay = ParallaxRay(eye, p.wallTangent, p.wallBitangent, n, input.edge);
    p.topRay = ParallaxRay(eye, p.topTangent, p.topBitangent, n, input.edge);
    float edgeFade = saturate(input.edge * 2.0 - 1.25) / 0.75;
    p.fade = 1.0 - edgeFade * edgeFade;
    p.distance = length(input.view);
#endif
    return p;
}
