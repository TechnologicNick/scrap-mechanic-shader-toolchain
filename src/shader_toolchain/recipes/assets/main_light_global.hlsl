#if PS_CAMERA_LIGHT
float3 CameraLight(DeferredSurface surface)
{
    float distance = saturate(cb_fCameraLightInvRange * surface.cameraRange);
    float3 toCamera = -normalize(surface.viewPosition);
    float facing = dot(surface.normal, toCamera);
    float intensity = cb_fCameraLightIntensity * (1.0 - distance) * surface.materialVisibility;
    intensity = (facing * 0.75 + 0.25) * intensity;
#if !PS_SHADER_QUALITY_LOW
    float alignment = SimpleAlignment(surface, toCamera);
#endif
    float3 color = cb_vCameraLightColor.rgb * intensity;
    float3 lighting = surface.albedo.rgb * color;
#if !PS_SHADER_QUALITY_LOW
    float specular = SimpleSpecular(surface, alignment, intensity);
    lighting = lighting * surface.diffuseCompensation + color * specular;
#endif
    return max(0.0, lighting);
}
#endif

#if PS_DIRECTIONAL_LIGHT
float3 DirectionalLight(DeferredSurface surface)
{
    float3 direction = -cb_vDirectionalLightDirectionView;
    float facing = dot(surface.normal, direction);
#if PS_SHADOW_QUALITY_OFF
    float shadow = 1.0;
#elif PS_TEMPORAL_AO_CASCADE
    float shadow = surface.sunVisibility;
#else
    float cascade = CascadeVisibility(surface.worldPosition, -surface.linearDepth);
    float fade = saturate((facing + 0.4) * (1.0 / 0.6));
    // The cascade and foliage paths each evaluate the cloud ray in the shipped shader.
    float shadow = saturate(cascade * (fade * fade * (fade * -2.0 + 3.0)) - CloudShadow(surface.worldPosition));
#endif
    float angle = SunAngle(facing);
    float diffuse = SunAngle(facing * shadow);
    float3 color = DirectionalColor(angle, surface.viewDistance, surface.materialVisibility, shadow);
#if PS_SHADER_QUALITY_HIGH
    LightSample light;
    light.direction = direction;
    light.facing = facing;
    light.occlusion = 1.0 - shadow;
    light.intensity = cb_fDirectionalLightIntensity;
    light.diffuse = diffuse;
    light.rawColor = cb_vDirectionalLightColor * light.intensity;
    light.color = color;
    float3 lighting = ShadeProfileLight(surface, light);
#else
    float alignment = SimpleAlignment(surface, direction);
    float intensity = cb_fDirectionalLightIntensity * diffuse;
    float3 lighting = ShadeSimpleLight(surface, alignment, intensity, color);
#endif
    return lighting * surface.materialVisibility;
}
#endif

#if PS_HORIZON_LIGHT
float3 AddHorizonLight(DeferredSurface surface, float3 lighting)
{
    float distance = surface.viewDistance - cb_fHorizonLightStart;
    float range = 1.0 - saturate(cb_fHorizonLightInvRange * distance);
    float fade = pow(range, cb_fHorizonLightFalloff);
    float cosine = dot(surface.normal, cb_vHorizonLightDirection);
    float4 pole = cosine > 0.0 ? cb_vHorizonLightColorBottom : cb_vHorizonLightColorTop;
    float4 sky = lerp(cb_vHorizonLightColorMiddle, pole, abs(cosine));
    float unlit = 1.0 - dot(lighting, 1.0);
    float weight = unlit * unlit;
    float intensity = (sky.a * surface.diffuseCompensation) * fade;
    float3 ambient = (sky.rgb * intensity) * surface.albedo.rgb;
    return ambient * weight + lighting;
}
#endif
