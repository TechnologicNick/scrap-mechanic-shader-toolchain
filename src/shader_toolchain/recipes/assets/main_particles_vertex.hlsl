struct ParticleVertex
{
    float4 positionRotation : POS_ROT;
    float4 atlas : UV;
    float2 size : SIZE;
    float4 orientation : ORIENTATION;
    float cutoff : CUTOFF0;
    uint techniqueId : VS_TECH_INDEX;
    float4 color : COLOR;
    uint vertexId : SV_VertexID;
    uint instanceId : SV_InstanceID;
};

// One triangle strip per pivot. XY selects the atlas corner and ZW measures
// the offset from the pivot in units of the particle's width and height.
static const float4 corners[36] = {
    float4(0,1,-0.5,-0.5), float4(0,0,-0.5,0.5), float4(1,1,0.5,-0.5), float4(1,0,0.5,0.5),
    float4(0,1,-0.5, 0),   float4(0,0,-0.5,1),   float4(1,1,0.5, 0),   float4(1,0,0.5,1),
    float4(0,1, 0,   0),   float4(0,0, 0,  1),   float4(1,1,1,   0),   float4(1,0,1,  1),
    float4(0,1,-1,   0),   float4(0,0,-1,  1),   float4(1,1,0,   0),   float4(1,0,0,  1),
    float4(0,1,-0.5,-1),   float4(0,0,-0.5,0),   float4(1,1,0.5,-1),   float4(1,0,0.5,0),
    float4(0,1, 0,  -1),   float4(0,0, 0,  0),   float4(1,1,1,  -1),   float4(1,0,1,  0),
    float4(0,1,-1,  -1),   float4(0,0,-1,  0),   float4(1,1,0,  -1),   float4(1,0,0,  0),
    float4(0,1, 0,  -0.5), float4(0,0, 0,  0.5), float4(1,1,1,  -0.5), float4(1,0,1,  0.5),
    float4(0,1,-1,  -0.5), float4(0,0,-1,  0.5), float4(1,1,0,  -0.5), float4(1,0,0,  0.5)
};

float2 RotateCorner(float2 corner, float2 size, float angle, uint flags, out float2 tangent)
{
    float sine, cosine;
    sincos(angle, sine, cosine);
    tangent = float2(sine, cosine);

    // Scale in the particle's local axes or in the rotated billboard axes.
    bool scaleAfter = (flags & 0x20000000u) != 0;
    float2 scale = 1.0;
    float2 local = size * corner;
    if (scaleAfter)
    {
        scale = size;
        local = corner;
    }
    float2 rotated;
    rotated.x = local.y * sine + local.x * cosine;
    rotated.y = local.x * -sine + local.y * cosine;
    return rotated * scale;
}

#if VS_TYPE_SPRITE
// Keep the products in component order. Expanding the rotation matrix
// directly lets FXC regroup these into different dot products.
float4 QuaternionProduct(float4 a, float4 b)
{
    float4 result;
    result.x = a.w * b.x + b.w * a.x + a.y * b.z - a.z * b.y;
    result.y = a.w * b.y + b.w * a.y + a.z * b.x - a.x * b.z;
    result.z = a.w * b.z + b.w * a.z + a.x * b.y - a.y * b.x;
    result.w = a.w * b.w - dot(a.xyz, b.xyz);
    return result;
}

float3 RotateByQuaternion(float4 q, float3 axis)
{
    float4 inverse = float4(-q.xyz, q.w);
    return QuaternionProduct(QuaternionProduct(q, float4(axis, 0)), inverse).xyz;
}

float3 OrientedSprite(float4 q, float2 offset)
{
    float3 up = RotateByQuaternion(q, float3(0, 1, 0));
    float3 right = RotateByQuaternion(q, float3(1, 0, 0));
    return right * offset.x + up * offset.y;
}
#endif

float3 PlaceParticle(float3 center, float2 offset, float4 orientation, uint flags, inout float4 tint)
{
    float3 world;
    float3 camera = viewToWorld._m03_m13_m23;
#if VS_TYPE_SPRITE || VS_TYPE_AXIAL_SELF
    if (flags & 0x01000000u)
#endif
    {
        float3 up = viewToWorld._m01_m11_m21;
        float3 ray = normalize(center.zxy - camera.zxy).yzx;
        float3 right = cross(ray, up);
        world = center + (offset.x * right + offset.y * up);
    }
#if VS_TYPE_SPRITE
    else
#if VS_TYPE_AXIAL_SELF
    if (flags & 0x04000000u)
#endif
    {
        world = center + OrientedSprite(orientation, offset);
    }
#endif
#if VS_TYPE_AXIAL_SELF
    else
    {
        float3 toCamera = camera - center;
        float3 facing = normalize((toCamera + viewToWorld._m02_m12_m22) * 0.5);
        float3 axis = orientation.xyz;
        float3 side = normalize(cross(facing, axis));
        float angleFade = 6.0 - dot(facing, axis) * 6.0;
        float fade = saturate(angleFade * length(toCamera));
        world = center + (side * offset.x + axis * offset.y);

        bool onlyAlpha = (flags & 0x00100000u) != 0;
        float4 faded = tint * fade;
        tint = onlyAlpha ? float4(tint.rgb, faded.a) : faded;
    }
#endif
    return world;
}

#if VS_SHADOWS
// This pass always uses the third cascade, without the per-layer depth bias.
float ParticleVisibility(float3 world)
{
    float3 shadow = mul(cb_arrCascades[2], float4(world, 1)).xyz;
    float visibility = 1.0;
    if (all(shadow < 1.0 && shadow > 0.0))
        visibility = 0.35 + 0.65 * FilterCascade(shadow, 2, 0.0);
    return visibility;
}
#endif

#if FORWARD
#if NORMALS
// Mirrored billboards reverse the corresponding light axis. FXC merges
// these tests with the clustered lighting branch and writes Z before
// adjusting XY. Sun-only passes already have a lit particle here.
void OrientParticleLight(float2 size, float2 tangent, bool lit, inout ParticleVaryings output)
{
    [branch] if (lit)
    {
        float2 axes = sign(size);
        output.lightDirection.xy *= float2(axes.x, -axes.y);
    }
    [branch] if (lit)
        output.tangent = tangent;
}
#endif

void ShadeParticle(ParticleVertex vertex, float3 world, float3 view, float2 screen,
                   float2 tangent, bool useAtmosphere, inout ParticleVaryings output)
{
    uint packed = arrTechniquesVS[vertex.techniqueId].uTranslucencyFlatness;
    float flatness = float(packed >> 16) / 65535.0;
    float3 viewCenter = mul(worldToView, float4(vertex.positionRotation.xyz, 1)).xyz;
    float3 normal = normalize(lerp(view - viewCenter, -view, flatness));
#if VS_SHADOWS
    float visibility = 1.0;
    if (useAtmosphere)
        visibility = ParticleVisibility(world);
#endif

    float3 sun = -cb_vDirectionalLightDirectionView;
    float nDotL = dot(normal, sun);
    float translucency = float(packed & 65535u) / 65535.0;
    float sunWrap = translucency + 0.9;
    float facing = saturate(nDotL * 0.5 + sunWrap);
#if VS_SHADOWS
    facing *= visibility;
#endif
    output.light = max(0.35, facing) * cb_vInvCorrectedDirectionalLightColor;
#if NORMALS
    float intensity = max(0.001, cb_fDirectionalLightIntensity + cb_fDirectionalLightIntensity);
    output.lightDirection = cb_vDirectionalLightDirectionView * -intensity;
#endif
#if VS_CLUSTER_LIGHT
    IlluminateParticle(screen, view, normal, translucency, world, useAtmosphere, output);
#elif NORMALS
    OrientParticleLight(vertex.size, tangent, true, output);
#endif
}
#endif

ParticleVaryings mainVS(ParticleVertex vertex)
{
    ParticleVaryings output;
    uint id = vertex.techniqueId;
    uint flags = arrTechniquesVS[id].uData;
    uint pivot = (flags >> 16) & 15u;
    float4 corner = corners[pivot * 4 + vertex.vertexId];
    output.techniqueId = arrTechniquesVS[id].uPSTechIndex;
#if CUTOFF
    output.cutoff = vertex.cutoff;
#endif

    float2 tangent;
    float2 offset = RotateCorner(corner.zw, vertex.size, vertex.positionRotation.w, flags, tangent);
    float3 center = vertex.positionRotation.xyz;
    output.tint = vertex.color.wzyx;
    float3 world = PlaceParticle(center, offset, vertex.orientation, flags, output.tint);
    float4 view = mul(worldToView, float4(world, 1));
    bool useAtmosphere = (flags & 0x00400000u) != 0;
#if VS_SHADOWS
    if (useAtmosphere)
    {
        float height = mul(viewToWorld, view).z;
        float4 fog = VertexFog(view.xyz, height);
        output.tint.rgb = lerp(output.tint.rgb, fog.rgb, fog.a);
        output.tint.a *= 1.0 - fog.a;
    }
#endif
    float4 clip = mul(cb_xViewToProjection, view);

    // Bias projected depth separately from the billboard's clip-space size.
    float biasedZ = arrTechniquesVS[id].fDepth * 0.000339685 + view.z;
    float4 projected = mul(cb_xViewToProjection, float4(view.xy, biasedZ, 1));
    float deviceDepth = projected.z / projected.w;
    clip.z = deviceDepth * clip.w;
    output.position = clip;
    float2 screen = clip.xy / clip.w * float2(0.5, -0.5) + 0.5;
    output.screen = screen * cb_vRenderScale;
    output.depth = cb_xViewToProjection._m23 / (deviceDepth + cb_xViewToProjection._m22);
    output.uv = corner.xy * vertex.atlas.zw + vertex.atlas.xy;

#if FORWARD
#if UNLIT
    bool lit = (flags & 0x08000000u) == 0;
#else
    bool lit = true;
#endif
    output.light = 0.0;
#if NORMALS
    output.tangent = 0.0;
    output.lightDirection = 0.0;
#endif
#if UNLIT && !VS_SHADOWS && !VS_CLUSTER_LIGHT
    // Select the cheap sun-only result without branching.
    [flatten]
#endif
    if (lit)
        ShadeParticle(vertex, world, view.xyz, screen, tangent, useAtmosphere, output);
#if NORMALS && VS_CLUSTER_LIGHT
    OrientParticleLight(vertex.size, tangent, lit, output);
#endif
#endif
    return output;
}
