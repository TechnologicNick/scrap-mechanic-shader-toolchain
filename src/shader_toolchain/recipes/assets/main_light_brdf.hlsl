float NarrowLobe(DeferredSurface surface, float alignment, float intensity)
{
    float peak = pow(alignment, surface.specularExponent);
    return (peak * intensity) * surface.specularScale;
}

float StandardLobe(DeferredSurface surface, float alignment, float intensity)
{
    float response = alignment * alignment - surface.specularBias;
    float width = 1.0 + surface.specularBias;
    return saturate(surface.specularPower * (response * width) * intensity);
}

float AnisotropicBroadLobe(DeferredSurface surface, float alignment, float intensity, float exponent)
{
    float width = exponent * 0.5 + surface.specularBias;
    float response = alignment * alignment - surface.specularBias;
    width += 0.5;
    return saturate(surface.specularPower * (response * width) * intensity);
}

#if !PS_SHADER_QUALITY_HIGH || PS_CAMERA_LIGHT
// The simple material model combines narrow and broad specular responses.
// The camera uses it above low quality. At high quality the local lights
// instead select their specular lobes from the G-buffer material profile.
float SimpleAlignment(DeferredSurface surface, float3 direction)
{
    float3 halfVector = normalize(surface.viewDirection + direction);
    return dot(halfVector, surface.normal) * 0.5 + 0.5;
}

float SimpleSpecular(DeferredSurface surface, float facing, float intensity)
{
    float narrow = NarrowLobe(surface, abs(facing), intensity);
    float broad = StandardLobe(surface, abs(facing), intensity);
    return max(broad, narrow);
}

float3 ShadeSimpleLight(DeferredSurface surface, float facing, float intensity, float3 color)
{
    float3 diffuse = surface.albedo.rgb * color;
    float specular = SimpleSpecular(surface, facing, intensity);
#if !PS_SHADER_QUALITY_LOW
    diffuse *= surface.diffuseCompensation;
#endif
    return diffuse + specular * color;
}
#endif

#if PS_SHADER_QUALITY_HIGH
// PackMaterial stores the model in the low three bits and the profile table
// index in the upper five. The blue channel depends on the selected model.
struct LightSample
{
    float3 direction;
    float facing;
    float occlusion;
    float intensity;
    float diffuse;
    float3 rawColor;
    float3 color;
};

float HairLobe(DeferredSurface surface, LightSample light, uint index)
{
    float alongLight = dot(surface.tangent, light.direction);
    float alongView = dot(surface.tangent, surface.viewDirection);
    float2 across = sqrt(1.0 - float2(alongLight * alongLight, alongView * alongView));
    float reflection = max(0.0, across.x * across.y - alongLight * alongView);
    return pow(reflection, cb_profiles.arrHair[index].fShininess);
}

float AnisotropicLobe(DeferredSurface surface, float3 halfVector, float2 axes, float exponent)
{
    float3 bitangent = normalize(cross(surface.normal, surface.tangent));
    float2 offset = float2(dot(surface.tangent, halfVector), dot(bitangent, halfVector));
    float2 width = max(0.0001, axes);
    offset /= width;
    offset *= offset;
    float radius = min(1.0, offset.x + offset.y);
    return (1.0 - pow(radius, exponent)) * surface.specularScale;
}

float3 ShadeProfileLight(DeferredSurface surface, LightSample light)
{
    uint index = surface.profileIndex;
    float specular = surface.material.x;
    float gloss = surface.material.y;
    float detail = surface.material.z;
    float3 albedo = surface.albedo.rgb;
    float3 halfVector = normalize(surface.viewDirection + light.direction);
    float alignment = abs(dot(halfVector, surface.normal) * 0.5 + 0.5);
    float viewCosine = surface.viewCosine;
    float grazing = 1.0 - abs(viewCosine);
    float grazingSquared = surface.grazingSquared;

    float intensity = light.intensity * light.diffuse;
    float3 diffuse = (albedo * light.color) * surface.diffuseCompensation;
    float3 tint = light.color;
    float narrow;
    float broad;
    if (surface.model == MODEL_FOLIAGE || surface.model == MODEL_CLUTTER)
    {
        // Vegetation transmits backlighting through the least occluded regions.
        float unoccluded = 1.0 - detail;
        float transmission = max(0.0, dot(-light.direction, surface.viewDirection));
        transmission *= grazingSquared;
        transmission *= saturate(unoccluded * 0.645 - 0.3);
        transmission = min(1.0, transmission);
        float3 transmitted = albedo * light.rawColor;
        transmission *= saturate(light.intensity);
        diffuse += transmitted * transmission;
        narrow = NarrowLobe(surface, alignment, intensity);
        broad = StandardLobe(surface, alignment, intensity);
    }
    else if (surface.model == MODEL_SKIN)
    {
        // Skin adds a profile-colored term scaled by the sampled thickness.
        float strength = cb_profiles.arrSkin[index].fSubdermalStrength;
        float back = dot(-light.direction, surface.viewDirection) * 0.5 + 0.5;
        float backSquared = back * back;
        float wrap = light.diffuse * alignment * strength
                + cb_profiles.arrSkin[index].fSubdermalOffset;
        float scatter = backSquared * grazingSquared * cb_profiles.arrSkin[index].fTranslucency;
        float transmission = max(wrap, scatter) * light.intensity * detail;
        diffuse += transmission * cb_profiles.arrSkin[index].vSubdermalColor;
        float peak = pow(alignment, surface.specularExponent);
        float exponent = surface.specularExponent * cb_profiles.arrSkin[index].fBroadLobeScale;
        float lobe = pow(alignment, exponent);
        narrow = max(lobe * lobe, peak) * intensity * (gloss * gloss);
        float edge = abs(grazing) * abs(grazing);
        edge *= edge;
        broad = (min(1.0, abs(grazing) * edge) * gloss) * intensity;
    }
    else if (surface.model == MODEL_HAIR)
    {
        // Hair uses the angle of the strand relative to the viewer and the light.
        float compensation = cb_profiles.arrHair[index].fDiffuseCompensation;
        float brightness = max(max(albedo.r, albedo.g), albedo.b);
        float brightnessLoss = 1.0 - brightness;
        float lobe = HairLobe(surface, light, index);
        float strength = brightness * compensation + 1.0;
        narrow = lobe * (intensity * strength) * surface.specularScale;
        float transmission = grazingSquared * brightnessLoss;
        transmission = saturate(transmission * cb_profiles.arrHair[index].fTranslucency);
        diffuse += (albedo * light.rawColor) * (transmission * saturate(light.intensity));
        broad = StandardLobe(surface, alignment, intensity);
    }
    else if (surface.model == MODEL_TRANSLUCENT)
    {
        float thicknessSquared = detail * detail;
        narrow = NarrowLobe(surface, alignment, intensity);
        // Translucent surfaces wrap the broad highlight around the terminator.
        float wrap = light.facing * 0.75 + 0.25;
        float complement = 1.0 - wrap;
        float response = max(0.75, wrap) - thicknessSquared * abs(viewCosine);
        response += complement * grazingSquared;
        response = min(response, 1.0 - light.occlusion);
        response = light.intensity * response * 0.75;
        broad = StandardLobe(surface, alignment, response);
    }
    else if (surface.model == MODEL_METAL)
    {
        float2 axes = cb_profiles.arrMetal[index].vAnisotropy;
        float exponent = specular * cb_profiles.arrMetal[index].fShininess;
        narrow = AnisotropicLobe(surface, halfVector, axes, exponent) * intensity;
        float4 metal = cb_profiles.arrMetal[index].vSpecularColor;
        float3 loss = 1.0 - lerp(albedo, metal.rgb, metal.a);
        float average = abs(dot(loss, 1.0 / 3.0));
        tint += average * cb_profiles.arrMetal[index].fDiffuseCompensation;
        broad = AnisotropicBroadLobe(surface, alignment, intensity, exponent);
    }
    else [branch] if (surface.model == MODEL_VOXEL_TERRAIN)
    {
        float aspect = (1.0 - specular) * gloss;
        float2 axes = float2(1.0, aspect * -0.9 + 1.0);
        narrow = AnisotropicLobe(surface, halfVector, axes, specular) * intensity;
        broad = AnisotropicBroadLobe(surface, alignment, intensity, specular);
    }
    else
    {
        narrow = NarrowLobe(surface, alignment, intensity);
        broad = StandardLobe(surface, alignment, intensity);
    }
    return max(broad, narrow) * tint + diffuse;
}
#endif
