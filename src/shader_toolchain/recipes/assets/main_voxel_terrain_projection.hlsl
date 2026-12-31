// Vertical surfaces wrap around the chunk. Even octants use a single
// projection. Odd octants interpolate across a corner between two axes.
static const float2 wallAxes[9] = {
    float2(0, 1), float2(0, 0), float2(-1, 0), float2(0, 0), float2(0, -1),
    float2(0, 0), float2(1, 0), float2(0, 0), float2(0, 1)
};

uint WallOctant(float2 n)
{
    bool positiveX = n.x >= 0.0;
    bool positiveY = n.y >= 0.0;
    uint east = positiveY ? (n.x < n.y ? 1 : 0) : (n.x < -n.y ? 6 : 7);
    uint west = positiveY ? (-n.x < n.y ? 2 : 3) : (n.y < n.x ? 5 : 4);
    return positiveX ? east : west;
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
// The wall and top projections share the normal but have different tangent planes.
float3 TerrainEye(float3 eye, float3 tangent, float3 bitangent, float3 normal)
{
    return normalize(float3(dot(tangent, eye), dot(bitangent, eye), dot(normal, eye)));
}

// Bias grazing rays towards the normal at a terrain edge.
float GrazingWeight(float z)
{
    float t = 1.0 - abs(z);
    t *= t;
    t *= t;
    return t * t;
}

float3 ParallaxRay(float3 ray)
{
    ray = normalize(ray);
    return ray / ray.z;
}
#endif

TerrainProjection ProjectTerrain(TerrainVaryings input)
{
    TerrainProjection p;
    float3 n = normalize(input.normal);
#if PARALLAX
    float3 eye = normalize(viewToWorld._m03_m13_m23 - input.world);
    p.distance = length(input.view);
#endif
    float side = sign(n.z);
    p.normal = n;
    p.wallTangent = cross(n, float3(0, 0, -1));
    p.topTangent = cross(n, float3(0, -side, 0));
#if PARALLAX
    float edgeBias = input.edge * 2.0 - 1.25;
#endif
    p.edge = input.edge * 2.0 - 1.0;

    uint octant = WallOctant(n.xy);
    bool corner = (octant & 1u) == 1u;
    float slope = corner ? min(abs(n.x), abs(n.y)) / max(abs(n.x), abs(n.y)) : 0.0;
    uint primary = octant + uint(corner);
    uint secondary = (octant + 8 - uint(corner)) & 7u;
    p.wall.xy = float2(dot(input.world.xy, wallAxes[primary]), input.world.z);
    p.otherWall = float2(dot(input.world.xy, wallAxes[secondary]), input.world.z);

    float sharp = saturate((slope - 0.75) * 4.0);
    float blend = lerp(sharp * sharp, slope, saturate(abs(p.edge) - 0.25));
    p.wall.zw = float2(1.0 - blend, blend);
    p.top = float4(input.world.xy, abs(n.z) * abs(n.z), 0);

    p.wallBitangent = cross(n, p.wallTangent);
    p.topBitangent = cross(n, p.topTangent) * side;
#if PARALLAX
    float3 wallEye = TerrainEye(eye, p.wallTangent, p.wallBitangent, n);
    float3 topEye = TerrainEye(eye, p.topTangent, p.topBitangent, n);

    float wallGrazing = GrazingWeight(wallEye.z);
    float topGrazing = GrazingWeight(topEye.z);
    float blendRay = 1.0 - max(0.0, input.edge);
    wallEye.z = lerp(wallGrazing * -0.6 + 1.0, wallEye.z, blendRay);
    topEye.z = lerp(topGrazing * -0.6 + 1.0, topEye.z, blendRay);

    float edgeFade = saturate(edgeBias) / 0.75;
    p.fade = 1.0 - edgeFade * edgeFade;
    p.wallRay = ParallaxRay(wallEye);
    p.topRay = ParallaxRay(topEye);
#endif
    return p;
}
