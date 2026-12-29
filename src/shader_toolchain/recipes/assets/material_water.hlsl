#if SM_TRANSPARENT && PS_WATER
// Water uses a narrow smooth highlight around the sun. The same highlight
// raises the opacity of the surface at the edge of a reflected light.
float2 WaterResponse(MaterialSurface surface, float3 view)
{
    float3 light = normalize(-cb_vDirectionalLightDirectionView);
    float3 halfVector = normalize(light + view);
    float alignment = abs(dot(halfVector, surface.normal) * 0.5 + 0.5);
    float roughness = 1.0 - surface.gloss;
    float smoothness = 1.0 - roughness * roughness;
    float peak = smoothstep(0.995 * smoothness, 1.0, alignment * alignment);
    float highlight = saturate(peak * smoothness);

    float facing = max(0.01, dot(surface.normal, view));
    float fresnel = 1.0 - min(1.0, pow(facing, max(0.1, 4.0 * surface.gloss)));
    float alpha = clamp(fresnel, 0.25, 0.8) * surface.specular + highlight;
    alpha = saturate((1.0 - surface.specular) * 0.25 + alpha);
    return float2(highlight, alpha);
}

#if PS_PERM_TRANSPARANT_BEHIND
ForwardOutput commonPS(MaterialVaryings input)
{
    TestSceneDepth(input.screen);
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface = ReadSurface(input);
    float2 response = WaterResponse(surface, view);
    float3 illumination = cb_vDirectionalLightColor;
    float3 reflection = 0.12;
#if PS_REFLECTION_SINGLE
    float3 ray = mul((float3x3)viewToWorld, reflect(-view, surface.normal));
    reflection = taReflection.SampleLevel(LinearMirrorMirror_s, float3(ProbeUv(ray), 0), ProbeLod(surface.gloss)).rgb;
    float3 ambient = 0.0;
    if (cb_fDirectionalLightIntensity == 0.0)
    {
        float3 normal = mul((float3x3)viewToWorld, surface.normal);
        ambient = taReflection.SampleLevel(LinearMirrorMirror_s, float3(ProbeUv(normal), 0), 5).rgb + 0.125;
    }
    illumination += ambient;
#endif
    float3 color = surface.albedo * illumination + illumination * response.x;
    color += surface.specular * reflection;
    float alpha = max(1.2, 1.5 * (cb_fDirectionalLightIntensity * response.y));
    return AccumulateBehind(color, alpha, input.screen.z, color);
}
#endif
#endif
