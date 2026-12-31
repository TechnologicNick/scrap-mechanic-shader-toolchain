#if SM_CLUSTERED || (SM_MATERIAL_SUN && (PS_GLASS || PS_GLASS_OPAQUE))
// Sunlight seeds the component-wise maximum. Lights marked additive
// accumulate independently. Glass also tracks transmission and highlights.
struct MaterialLighting
{
    float3 strongest;
    float3 additive;
    float transmitted;
    float highlight;
};
#endif

#if SM_MATERIAL_SUN
#if PS_GLASS || PS_GLASS_OPAQUE
struct GlassView
{
    float3 direction;
    float depth;
    float distance;
#if PS_SHADER_QUALITY_HIGH
    float3 worldPosition;
#endif
};

GlassView PrepareGlassView(float3 position, float3 direction)
{
    GlassView view;
    view.direction = direction;
    view.depth = -position.z;
#if PS_SHADER_QUALITY_HIGH
    view.worldPosition = mul(viewToWorld, float4(position, 1)).xyz;
#endif
    view.distance = length(position);
    return view;
}

// The same gloss curve controls sun and local highlights. Its complement
// sets the reflection and refraction mip levels.
struct GlassResponse
{
    float roughness;
    float scale;
    float exponent;
};

GlassResponse PrepareGlassResponse(MaterialResponse material)
{
    GlassResponse response;
    float glossSquared = material.gloss * material.gloss;
    response.roughness = 1.0 - material.gloss;
    response.scale = dot(material.specular.xx, material.gloss.xx);
    response.exponent = glossSquared * 750.0 + 35.0;
    return response;
}

float GlassHighlight(GlassResponse response, float3 normal, float3 view,
                     float3 light, float intensity)
{
    float3 halfVector = normalize(light + view);
    float alignment = abs(dot(halfVector, normal) * 0.5 + 0.5);
    return saturate(pow(alignment, response.exponent) * intensity * response.scale);
}

MaterialLighting GlassSun(MaterialSurface surface, GlassView view, GlassResponse response,
                          float3 light, float occlusion, float visibility)
{
    MaterialLighting sun = (MaterialLighting)0;
#if SM_SIMPLE_OPAQUE_GLASS
    sun.strongest = 0.4;
#endif
    if (bool(cb_fDirectionalLightIntensity))
    {
        float nDotL = dot(surface.normal, light);
#if SM_GLASS_PASS && PS_SHADER_QUALITY_HIGH
        visibility = TransparentVisibility(view.worldPosition, view.depth, nDotL);
#endif
        float angle = SunAngle(nDotL);
#if PS_TRANSMISSION
        float transmission = max(0.0, nDotL) * cb_glass.fTransmissionRange + cb_glass.fTransmissionBase;
#if PS_SHADER_QUALITY_HIGH
        transmission = min(transmission, visibility);
#else
        transmission = min(1.0, transmission);
#endif
#else
        float transmission = min(abs(nDotL), visibility);
#endif
        sun.strongest = DirectionalColor(angle, view.distance, occlusion, visibility)
                      * cb_fDirectionalLightIntensity;
        sun.transmitted = transmission * (cb_fDirectionalLightIntensity * visibility);
        sun.highlight = GlassHighlight(response, surface.normal, view.direction, light, transmission);
    }
    return sun;
}

float GlassFresnel(MaterialSurface surface, float3 view)
{
    float gloss = surface.response.gloss;
    float facing = dot(view, surface.normal);
#if PS_LEGACY_GLASS
    float base = gloss * 0.12 + 0.01;
#else
    float base = gloss * 0.5 + 0.01;
#endif
    return base + (1.0 - base) * pow(1.0 - facing, 5.0);
}

#endif

#if PS_SHADER_QUALITY_LOW && !PS_GLASS_OPAQUE
float SurfaceHighlight(MaterialSurface surface, float3 view, float3 light, float visibility)
{
    MaterialResponse material = surface.response;
    float3 halfVector = normalize(light + view);
    float alignment = abs(dot(halfVector, surface.normal) * 0.5 + 0.5);
    float diffuseShare = 1.0 - material.specular;
    float gloss2 = material.gloss * material.gloss;
    float bias = diffuseShare + gloss2 * -0.5;
    float peak = pow(alignment, gloss2 * 750.0 + 35.0);
    float scale = dot(material.specular.xx, material.gloss.xx);

    float grazing = 1.0 - abs(dot(view, surface.normal));
#if PS_MATERIAL_METAL || PS_MATERIAL_HAIR
    float rim = pow(max(0.01, grazing * (0.5 + material.gloss)), gloss2 * 2.4 + 1.8);
#else
    float exponent = gloss2 * (material.specular * 1.2 + 0.5) + 1.8;
    float rim = pow(max(0.01, grazing * (1.0 + material.gloss)), max(0.01, exponent));
#endif
    float falloff = (alignment * alignment - bias) * (1.0 + bias);
    return max(saturate(rim * falloff * visibility), peak * visibility * scale);
}
#endif

#endif
