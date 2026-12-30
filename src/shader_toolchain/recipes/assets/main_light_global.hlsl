#if PS_CAMERA_LIGHT
float3 CameraLight(DeferredSurface surface)
{
    float range = 1.0 - saturate(cb_fCameraLightInvRange * surface.cameraRange);
    float3 toCamera = -normalize(surface.viewPosition);
    float facing = dot(surface.normal, toCamera) * 0.75 + 0.25;
    float intensity = (cb_fCameraLightIntensity * range) * surface.materialVisibility;
    intensity *= facing;
    float3 color = cb_vCameraLightColor.rgb * intensity;
#if PS_SHADER_QUALITY_LOW
    float3 lighting = color * surface.albedo.rgb;
#else
    float3 lighting = ShadeSimpleLight(surface, toCamera, intensity, color);
#endif
    return max(0.0, lighting);
}
#endif

#if PS_DIRECTIONAL_LIGHT
// Distance flattens the AO-dependent knee of the time-of-day lighting ramp.
float SunResponse(float lightMapNormal, float visibility, float viewDistance)
{
    float fade = min(1.0, viewDistance * 0.004);
    float nearWeight = (1.0 - fade) * (1.0 - fade);
    visibility = lerp(visibility, 1.0, fade);
    visibility *= visibility;
    float farCurve = 0.4 * (visibility * visibility);
    float nearCurve = visibility * 0.200000018 + 0.4;
    float knee = lerp(farCurve, nearCurve, nearWeight);
    float ramp = saturate(lightMapNormal - knee) / (1.0 - knee);
    return lerp(knee, 1.2, ramp * ramp);
}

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
    float lightMapNormal = facing * 0.5 + 0.5;
    float diffuse = (facing * shadow) * 0.5 + 0.5;
    float response = SunResponse(lightMapNormal, surface.materialVisibility, length(surface.viewPosition));
    float2 uv = float2(cb_fTimeOfDay, saturate(lightMapNormal));
    float3 daylight = tLightColorMap.SampleLevel(LinearWrapClamp, uv, 0).rgb;
    float3 color = lerp(cb_vDirectionalShadowColor, daylight, lightMapNormal * shadow);
    color *= cb_fDirectionalLightMapMul * response;
#if PS_SHADER_QUALITY_HIGH
    LightSample light;
    light.direction = direction;
    light.facing = facing;
    light.visibility = shadow;
    light.intensity = cb_fDirectionalLightIntensity;
    light.diffuse = diffuse;
    light.rawColor = cb_vDirectionalLightColor * light.intensity;
    light.color = color;
    float3 lighting = ShadeProfileLight(surface, light);
#else
    float intensity = cb_fDirectionalLightIntensity * diffuse;
    float3 lighting = ShadeSimpleLight(surface, direction, intensity, color);
#endif
    return lighting * surface.materialVisibility;
}
#endif

#if PS_HORIZON_LIGHT
float3 AddHorizonLight(DeferredSurface surface, float3 lighting)
{
    float distance = length(surface.viewPosition) - cb_fHorizonLightStart;
    float range = 1.0 - saturate(cb_fHorizonLightInvRange * distance);
    float fade = pow(range, cb_fHorizonLightFalloff);
    float cosine = dot(surface.normal, cb_vHorizonLightDirection);
    float4 pole = cosine > 0.0 ? cb_vHorizonLightColorBottom : cb_vHorizonLightColorTop;
    float4 sky = lerp(cb_vHorizonLightColorMiddle, pole, abs(cosine));
    float unlit = 1.0 - dot(lighting, 1.0);
    float intensity = (sky.a * surface.diffuseCompensation) * fade;
    float3 ambient = (sky.rgb * intensity) * surface.albedo.rgb;
    return ambient * (unlit * unlit) + lighting;
}
#endif
