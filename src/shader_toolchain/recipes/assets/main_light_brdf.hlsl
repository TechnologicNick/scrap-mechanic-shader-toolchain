float NarrowLobe(DeferredSurface surface, float alignment, float intensity)
{
    float peak = pow(alignment, surface.specularExponent);
    return (peak * intensity) * surface.specularScale;
}

float BroadLobe(DeferredSurface surface, float alignment, float intensity, float width)
{
    float response = alignment * alignment - surface.specularBias;
    return saturate(response * width * surface.specularPower * intensity);
}

#if !PS_SHADER_QUALITY_HIGH || PS_CAMERA_LIGHT
// The simple material model combines narrow and broad specular responses.
// The camera uses it above low quality. At high quality the local lights
// instead select their specular lobes from the G-buffer material profile.
float3 ShadeSimpleLight(DeferredSurface surface, float3 direction, float intensity, float3 color)
{
    float3 halfVector = normalize(surface.viewDirection + direction);
    float facing = dot(halfVector, surface.normal) * 0.5 + 0.5;
    float narrow = NarrowLobe(surface, abs(facing), intensity);
    float broad = BroadLobe(surface, abs(facing), intensity, 1.0 + surface.specularBias);
    float specular = max(broad, narrow);
    float3 diffuse = surface.albedo.rgb * color;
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
    float visibility;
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

float AnisotropicLobe(DeferredSurface surface, float3 halfVector, float2 width, float exponent)
{
    float3 bitangent = normalize(cross(surface.normal, surface.tangent));
    float2 offset = float2(dot(surface.tangent, halfVector), dot(bitangent, halfVector));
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
    float viewCosine = dot(surface.viewDirection, surface.normal);
    float grazing = 1.0 - abs(viewCosine);
    float grazingSquared = grazing * grazing;

    float intensity = light.intensity * light.diffuse;
    float3 diffuse = (albedo * light.color) * surface.diffuseCompensation;
    float3 tint = light.color;
    float narrow;
    float broad;
    if (surface.profile == 1 || surface.profile == 2)
    {
        narrow = NarrowLobe(surface, alignment, intensity);
        // Vegetation transmits backlighting through the least occluded regions.
        float transmission = max(0.0, dot(-light.direction, surface.viewDirection));
        transmission *= grazingSquared;
        transmission *= saturate((1.0 - detail) * 0.645 - 0.3);
        transmission = min(1.0, transmission) * saturate(light.intensity);
        diffuse += (albedo * light.rawColor) * transmission;

        broad = BroadLobe(surface, alignment, intensity, 1.0 + surface.specularBias);
    }
    else if (surface.profile == 3)
    {
        float peak = pow(alignment, surface.specularExponent);
        // Skin adds a profile-colored term scaled by the sampled thickness.
        float back = dot(-light.direction, surface.viewDirection) * 0.5 + 0.5;
        float scatter = back * back * grazingSquared * cb_profiles.arrSkin[index].fTranslucency;
        float wrap = alignment * light.diffuse * cb_profiles.arrSkin[index].fSubdermalStrength
                + cb_profiles.arrSkin[index].fSubdermalOffset;
        float transmission = max(wrap, scatter) * light.intensity * detail;
        diffuse += transmission * cb_profiles.arrSkin[index].vSubdermalColor;
        float exponent = surface.specularExponent * cb_profiles.arrSkin[index].fBroadLobeScale;
        float lobe = pow(alignment, exponent);
        narrow = max(peak, lobe * lobe) * intensity * (gloss * gloss);
        float edge = abs(grazing) * abs(grazing);
        edge *= edge;
        broad = (min(1.0, abs(grazing) * edge) * gloss) * intensity;
    }
    else if (surface.profile == 4)
    {
        // Hair uses the angle of the strand relative to the viewer and the light.
        float brightness = max(max(albedo.r, albedo.g), albedo.b);
        float strength = brightness * cb_profiles.arrHair[index].fDiffuseCompensation + 1.0;
        narrow = HairLobe(surface, light, index) * (strength * intensity) * surface.specularScale;
        float transmission = (1.0 - brightness) * grazingSquared;
        transmission = saturate(transmission * cb_profiles.arrHair[index].fTranslucency);
        diffuse += (albedo * light.rawColor) * (transmission * saturate(light.intensity));

        broad = BroadLobe(surface, alignment, intensity, 1.0 + surface.specularBias);
    }
    else if (surface.profile == 5)
    {
        narrow = NarrowLobe(surface, alignment, intensity);
        // Translucent surfaces wrap the broad highlight around the terminator.
        float wrap = light.facing * 0.75 + 0.25;
        float response = max(0.75, wrap) - (detail * detail) * abs(viewCosine);
        response += (1.0 - wrap) * grazingSquared;
        response = min(response, 1.0 - (1.0 - light.visibility));
        response = response * light.intensity * 0.75;
        broad = BroadLobe(surface, alignment, response, 1.0 + surface.specularBias);
    }
    else if (surface.profile == 6)
    {
        float2 axes = max(0.0001, cb_profiles.arrMetal[index].vAnisotropy);
        float exponent = specular * cb_profiles.arrMetal[index].fShininess;
        narrow = AnisotropicLobe(surface, halfVector, axes, exponent) * intensity;
        float4 metal = cb_profiles.arrMetal[index].vSpecularColor;
        float3 loss = 1.0 - lerp(albedo, metal.rgb, metal.a);
        float average = abs(dot(loss, 1.0 / 3.0));
        tint += average * cb_profiles.arrMetal[index].fDiffuseCompensation;
        float width = exponent * 0.5 + surface.specularBias + 0.5;
        broad = BroadLobe(surface, alignment, intensity, width);
    }
    else if (surface.profile == 7)
    {
        float aspect = (1.0 - specular) * gloss;
        float2 axes = max(float2(0.0001, aspect * -0.9 + 1.0), float2(1.0, 0.0001));
        narrow = AnisotropicLobe(surface, halfVector, axes, specular) * intensity;
        float width = specular * 0.5 + surface.specularBias + 0.5;
        broad = BroadLobe(surface, alignment, intensity, width);
    }
    else
    {
        narrow = NarrowLobe(surface, alignment, intensity);
        broad = BroadLobe(surface, alignment, intensity, 1.0 + surface.specularBias);
    }
    return max(narrow, broad) * tint + diffuse;
}
#endif
