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
#else
float2 WaterFrameUv(MaterialVaryings input, float3 view, float3 normal)
{
#if SM_DETAILED_LIGHTING
    // The fixed air-to-water ratio is below one, so the transmitted ray
    // always exists. Keep the original order of the two projections.
    const float eta = 1.0 / 1.33;
    float facing = dot(normal, view);
    float transmitted = sqrt(1.0 - (1.0 - facing * facing) * (eta * eta));
    float3 ray = view * eta + normal * (facing * -eta - transmitted);
    float scale = (0.1 * cb_fProjectionScale) / max(0.000001, -input.viewPosition.z);
    float2 offset = ray.xy * scale * cb_vContainerPixelSize;
    return offset * cb_vRenderScale + input.screen.xy;
#else
    return input.screen.xy;
#endif
}

ForwardOutput commonPS(MaterialVaryings input)
{
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface = ReadSurface(input);
    float2 response = WaterResponse(surface, view);
    float3 reflection = 0.0;
#if PS_REFLECTION_SINGLE
    float3 ray = mul((float3x3)viewToWorld, reflect(-view, surface.normal));
    float3 address = float3(ProbeUv(ray), 0);
    reflection = taReflection.SampleLevel(LinearMirrorMirror_s, address, ProbeLod(surface.gloss)).rgb * surface.specular;
#endif
    LocalLighting lights = (LocalLighting)0;
    lights.strongest = cb_vDirectionalLightColor;
    lights = ClusterLights(input, surface, view, lights);
#if PS_REFLECTION_MULTI
    reflection = lights.reflection * surface.specular;
#endif
    float3 illumination = lights.strongest + lights.additive;
#if PS_SHADER_QUALITY_HIGH
    float distance = length(input.viewPosition);
    float3 indirect = tIndirect.SampleLevel(PointClampClamp_s, input.screen.xy, 0).rgb;
    float luminance = dot(indirect, float3(0.299, 0.587, 0.114));
    indirect = (indirect * 1.13) * (luminance * 0.2 + 1.4);
    float average = dot(indirect, 1.0 / 3.0);
    float near = min(1.0, (distance + 1.5) * (1.0 / 6.0));
    float range = near * 1.25 + saturate((distance - 6.0) * 0.01);
    indirect *= range;
    reflection = lerp(reflection, indirect, 4.0 * (average * average));
#endif
    float3 color = lerp(surface.albedo * illumination, reflection, surface.specular);
    color += illumination * response.x;
    if (response.y > 0.001)
    {
        float2 uv = WaterFrameUv(input, view, surface.normal);
        float3 frame = tFrame.Sample(LinearClampClamp_s, uv).rgb;
        color = lerp(frame, color, response.y);
    }
#if PS_SHADER_QUALITY_HIGH
    float intensity = 3.0 * dot(indirect, 1.0 / 3.0);
    color = lerp(color, indirect, intensity * max(0.125, response.y));
#endif
    color = lerp(color, input.fog.rgb, input.fog.a);
    return WriteForward(color, 0.0, 1.0);
}
#endif
#endif
