// The G-buffer stores an octahedral view normal and a model-specific
// material payload. Keep both view and world space for clustered lighting.
struct DeferredSurface
{
    int3 pixel;
    float4 albedo;
    float4 material;
    uint model;
    uint profileIndex;
    float linearDepth;
    float cameraRange;
    float viewDistance;
    float3 viewPosition;
    float3 worldPosition;
    float3 viewDirection;
    float3 normal;
    float3 tangent;
    float materialVisibility;
    float sunVisibility;
    float viewCosine;
    float grazingSquared;
    float specularBias;
    float specularPower;
    float specularExponent;
    float specularScale;
    float diffuseCompensation;
};

float LinearDepth(float deviceDepth)
{
#if ORTHO
    return (1.0 - deviceDepth) * cb_vInverseCameraRange.y + cb_vNearFarViewCorner.x;
#else
    return cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + deviceDepth);
#endif
}

float3 ReconstructViewPosition(float2 uv, float depth)
{
    float2 clip = uv * float2(1, -1) + float2(0, 1);
    clip = clip * 2.0 - 1.0;
#if ORTHO
    float3 position;
    position.z = -depth;
    position.xy = cb_vNearFarViewCorner.zw * clip + cb_vViewTranslate;
#else
    float3 position = float3((cb_vNearFarViewCorner.zw * clip) * depth, -depth);
#endif
    return position;
}

float3 DecodeViewNormal(float2 encoded)
{
    float2 oct = encoded * 2.0 - 1.0;
    float z = 1.0 - abs(oct.x) - abs(oct.y);
    float fold = saturate(-z);
    float2 correction = oct >= 0.0 ? -fold.xx : fold.xx;
    return normalize(float3(oct + correction, z));
}

#if PS_SHADER_QUALITY_HIGH
// Invert the frame used by AnisotropyAngle in the G-buffer pass.
float3 DecodeTangent(float3 normal, float turn)
{
    float3 up = abs(normal.y) > 0.99 ? float3(1, 0, 0) : float3(0, 1, 0);
    float3 axisX = normalize(cross(normal, up));
    float3 axisY = cross(normal, axisX);
    float sine, cosine;
    sincos(6.28318548 * turn, sine, cosine);
    return axisX * cosine + axisY * sine;
}
#endif

void ResolveVisibility(inout DeferredSurface surface)
{
    float visibility = 1.0;
#if PS_TEMPORAL_AO_CASCADE
    float2 ao = tAo.Load(surface.pixel).xy;
#endif
    bool foliage = surface.model == MODEL_CLUTTER || surface.model == MODEL_FOLIAGE;
#if PS_TEMPORAL_AO_CASCADE
    visibility = ao.x;
    [branch] if (foliage)
        visibility = min(1.0, surface.material.z * ao.x + 0.5);
    else [branch] if (surface.model == MODEL_TRANSLUCENT)
        visibility = min(1.0, 0.35 + ao.x);
#else
    [branch] if (foliage)
        visibility = min(1.0, 0.5 + surface.material.z);
#endif

    // Cloud cover changes the cavity correction for every light on foliage.
#if PS_DIRECTIONAL_LIGHT && !PS_SHADOW_QUALITY_OFF
#if PS_TEMPORAL_AO_CASCADE
    surface.sunVisibility = saturate(ao.y - CloudShadow(surface.worldPosition));
#else
    surface.sunVisibility = min(1.0, 1.0 - CloudShadow(surface.worldPosition));
#endif
    if (foliage)
        visibility = saturate(max(0.0, 0.8 - surface.sunVisibility) * 0.2 + visibility);
#elif PS_TEMPORAL_AO_CASCADE
    if (foliage)
        visibility = saturate(saturate(0.8 - ao.y) * 0.2 + visibility);
#else
    if (foliage)
        visibility = max(0.0, visibility);
#endif
    surface.materialVisibility = visibility;
}

void PrepareSpecular(inout DeferredSurface surface)
{
    float specular = surface.material.x;
    float gloss = surface.material.y;
    bool metalOrTerrain = surface.model == MODEL_METAL || surface.model == MODEL_VOXEL_TERRAIN;
    // Metal and terrain use a fixed grazing offset and exponent scale.
    float2 curve = metalOrTerrain ? float2(0.5, 2.4) : float2(1.0, specular * 1.2 + 0.5);
    // Only metal and hair store a tangent angle in the material texture.
    // The terrain highlight uses the fixed up axis.
    surface.tangent = float3(0, 1, 0);
#if PS_SHADER_QUALITY_HIGH
    [branch] if (surface.model == MODEL_METAL || surface.model == MODEL_HAIR)
        surface.tangent = DecodeTangent(surface.normal, surface.material.z);
#endif
    float inverseSpecular = 1.0 - specular;
    surface.viewCosine = dot(surface.viewDirection, surface.normal);
    float grazing = 1.0 - abs(surface.viewCosine);
    float glossSquared = gloss * gloss;
    surface.specularScale = dot(specular.xx, gloss.xx);
    surface.specularExponent = glossSquared * 750.0 + 35.0;
    float exponent = max(0.01, glossSquared * curve.y + 1.8);
    surface.grazingSquared = grazing * grazing;
    surface.specularPower = pow(max(0.01, grazing * (curve.x + gloss)), exponent);
    surface.specularBias = mad(glossSquared, -0.5, inverseSpecular);
    surface.diffuseCompensation = 1.0 - max(0.0, specular - (1.0 - gloss));
}

DeferredSurface ReadDeferredSurface(float2 uv)
{
    DeferredSurface surface = (DeferredSurface)0;
    surface.pixel = int3((uint2)(uv * cb_vuViewportSize), 0);
    float depth = tDepth.Load(surface.pixel).x;
    surface.albedo = tDif.Load(surface.pixel);
    float2 encoded = tNor.Load(surface.pixel).xy;
    surface.material = tMat.Load(surface.pixel);
    surface.normal = DecodeViewNormal(encoded);
    surface.linearDepth = LinearDepth(depth);
    surface.viewPosition = ReconstructViewPosition(uv, surface.linearDepth);
    surface.viewDistance = length(surface.viewPosition);
    surface.worldPosition = mul(viewToWorld, float4(surface.viewPosition, 1)).xyz;
    surface.viewDirection = normalize(-surface.viewPosition);
    surface.cameraRange = surface.linearDepth * cb_vInverseCameraRange.x;
    uint tag = DecodeMaterialTag(surface.material.w);
    surface.profileIndex = MaterialProfileIndex(tag);
    surface.model = MaterialModel(tag);
    PrepareSpecular(surface);
    ResolveVisibility(surface);
    return surface;
}
