// The G-buffer stores an octahedral view normal and a model-specific
// material payload. Keep both view and world space for clustered lighting.
struct DeferredSurface
{
    int3 pixel;
    float4 albedo;
    float4 material;
    uint profile;
    uint profileIndex;
    float linearDepth;
    float cameraRange;
    float3 viewPosition;
    float3 worldPosition;
    float3 viewDirection;
    float3 normal;
    float3 tangent;
    float materialVisibility;
    float cloudShadow;
    float sunVisibility;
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
    float2 position = cb_vNearFarViewCorner.zw * clip + cb_vViewTranslate;
#else
    float2 position = (cb_vNearFarViewCorner.zw * clip) * depth;
#endif
    return float3(position, -depth);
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
    return cosine * axisX + sine * axisY;
}
#endif

void ResolveVisibility(inout DeferredSurface surface)
{
    bool foliage = surface.profile == 2 || surface.profile == 1;
    float visibility = 1.0;
#if PS_TEMPORAL_AO_CASCADE
    float2 ao = tAo.Load(surface.pixel).xy;
    if (foliage)
        visibility = min(1.0, surface.material.z * ao.x + 0.5);
    else
        visibility = surface.profile == 5 ? min(1.0, 0.35 + ao.x) : ao.x;
#else
    [branch] if (foliage)
        visibility = min(1.0, 0.5 + surface.material.z);
#endif

    // Cloud cover changes the cavity correction for every light on foliage.
#if PS_DIRECTIONAL_LIGHT && !PS_SHADOW_QUALITY_OFF
    surface.cloudShadow = CloudShadow(surface.worldPosition);
#if PS_TEMPORAL_AO_CASCADE
    surface.sunVisibility = saturate(ao.y - surface.cloudShadow);
#else
    surface.sunVisibility = min(1.0, 1.0 - surface.cloudShadow);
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
    float glossSquared = gloss * gloss;
    bool metal = surface.profile == 6 || surface.profile == 7;
    float scale = metal ? 2.4 : specular * 1.2 + 0.5;
    float base = metal ? 0.5 : 1.0;
    float grazing = 1.0 - abs(dot(surface.viewDirection, surface.normal));
    float exponent = max(0.01, glossSquared * scale + 1.8);
    surface.specularPower = pow(max(0.01, grazing * (base + gloss)), exponent);
    surface.specularExponent = glossSquared * 750.0 + 35.0;
    surface.specularBias = mad(glossSquared, -0.5, 1.0 - specular);
    surface.specularScale = dot(specular.xx, gloss.xx);
    surface.diffuseCompensation = 1.0 - max(0.0, specular - (1.0 - gloss));
}

DeferredSurface ReadDeferredSurface(float2 uv)
{
    DeferredSurface surface = (DeferredSurface)0;
    surface.pixel = int3((uint2)(uv * cb_vuViewportSize), 0);
    surface.linearDepth = LinearDepth(tDepth.Load(surface.pixel).x);
    surface.cameraRange = cb_vInverseCameraRange.x * surface.linearDepth;
    surface.albedo = tDif.Load(surface.pixel);
    surface.material = tMat.Load(surface.pixel);
    uint packed = (uint)(surface.material.w * 255.0 + 0.5);
    surface.profile = packed & 7u;
    surface.profileIndex = (packed >> 3) & 31u;
    surface.normal = DecodeViewNormal(tNor.Load(surface.pixel).xy);
    surface.tangent = float3(0, 1, 0);
#if PS_SHADER_QUALITY_HIGH
    if (surface.profile == 4 || surface.profile == 6)
        surface.tangent = DecodeTangent(surface.normal, surface.material.z);
#endif
    surface.viewPosition = ReconstructViewPosition(uv, surface.linearDepth);
    surface.viewDirection = normalize(-surface.viewPosition);
    surface.worldPosition = mul(viewToWorld, float4(surface.viewPosition, 1)).xyz;
    ResolveVisibility(surface);
    PrepareSpecular(surface);
    return surface;
}
