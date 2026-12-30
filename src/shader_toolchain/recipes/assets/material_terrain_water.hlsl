#if TERRAIN_WATER && SM_TRANSPARENT
float WaterDepth(float z)
{
    return cb_xViewToProjection._m23 / (z + cb_xViewToProjection._m22);
}

float3 WaterViewPoint(float2 uv, float depth)
{
    uv *= cb_vInvRenderScale;
    uv.y = 1.0 - uv.y;
    float2 ray = (uv * 2.0 - 1.0) * cb_vNearFarViewCorner.zw;
    return float3(ray * depth, -depth);
}

struct WaterLighting
{
    float3 irradiance;
    float3 reflection;
    float visibility;
    float fresnel;
    float sun;
};

WaterLighting LightWater(MaterialVaryings input, float3 view, float3 normal, float3 ray,
                         float distance, float depth, float2 fade)
{
    WaterLighting light = (WaterLighting)0;
    light.visibility = 1.0;
    if (cb_fDirectionalLightIntensity != 0.0)
    {
        float facing = dot(normal, -cb_vDirectionalLightDirectionView);
#if SM_WATER_SHADOWS
        light.visibility = TransparentVisibility(input.worldPosition, depth, facing);
#endif
        light.sun = light.visibility * 0.2 + 0.8;
        float diffuse = min(light.sun, abs(facing) * 0.25 + 0.75);
        light.irradiance = saturate((cb_vDirectionalLightColor * light.sun) * diffuse);
    }
    float edge = 1.0 - dot(normal, view);
#if TERRAIN_WATER_UNDER_SURFACE
    float square = abs(edge) * abs(edge);
    float fourth = square * square;
    light.fresnel = fourth * fourth;
#else
    float square = edge * edge;
    float fifth = (square * square) * edge;
    light.fresnel = max(fade.y, fifth * 0.9999 + 0.0001);
#endif
    float gloss = saturate((distance - 2.0) * 0.001) * -0.45 + 0.95;
#if PS_REFLECTION_SINGLE
    float3 direction = ray;
#if TERRAIN_WATER_UNDER_SURFACE
    direction.z += 0.25;
#else
    direction.z -= (1.0 - fade.x) * 0.05;
#endif
    float lod = 5.0 * pow(1.0 - gloss, 0.75);
    float3 address = float3(ProbeUv(normalize(direction)), 0);
    light.reflection = taReflection.SampleLevel(LinearMirrorMirror, address, lod).rgb;
#if PS_PERM_TRANSPARANT_BEHIND
    float3 ambient = 0.0;
    if (!bool(cb_fDirectionalLightIntensity))
    {
        float3 worldNormal = mul((float3x3)viewToWorld, normal);
        float3 sky = float3(ProbeUv(worldNormal), 0);
        ambient = taReflection.SampleLevel(LinearMirrorMirror, sky, 5).rgb + 0.125;
    }
    light.irradiance += ambient;
#endif
#elif PS_REFLECTION_OFF
    light.reflection = cb_vSkyColor.rgb;
#endif

#if SM_CLUSTERED
    MaterialSurface surface = (MaterialSurface)0;
    surface.normal = normal;
    surface.gloss = gloss;
    MaterialLighting lights = (MaterialLighting)0;
    lights.strongest = light.irradiance;
    float3 probe;
    AccumulateClusterLights(input, surface, view, depth, lights, probe);
    light.irradiance = lights.strongest + lights.additive;
#if PS_REFLECTION_MULTI
    light.reflection = probe;
#endif
#endif
    light.reflection *= light.fresnel;
    return light;
}

#if !TERRAIN_WATER_UNDER_SURFACE
float ShoreFoam(float shoreHeight, float2 slope)
{
    float height = 1.0 - min(1.0, abs(shoreHeight) + abs(shoreHeight));
    float tilt = abs(slope.x) + abs(slope.y);
    float flatness = 1.0 - min(1.0, tilt + tilt);
    return clamp(height * height - (1.0 - flatness * flatness), 0.0, 0.33);
}
#endif

float3 WaterGlint(float3 ray, float3 color, WaterLighting light, float distance,
                  float4 fade, float2 screen, float opacity)
{
#if TERRAIN_WATER_UNDER_SURFACE
    ray.z = (fade.w * -0.199999988 + ray.z) + 1.0;
    float3 palette = cb_fTodFactor * float3(60, 0.55, 0.45) + float3(80, 0.25, 0.5);
#else
    ray.z = (fade.w * 0.75 + ray.z) + 0.75;
    float3 palette = cb_fTodFactor * float3(60, 0.3, 0.45) + float3(80, 0.5, 0.5);
#endif
    float alignment = dot(normalize(ray), -cb_vDirectionalLightDirectionWorld);
    float glint = pow(abs(alignment), palette.x);
#if !TERRAIN_WATER_UNDER_SURFACE
    glint *= saturate((distance - 10.0) * 0.1);
#endif
    glint = cb_fGodRaysCloudCover * (glint * palette.y);
    if (cb_fDirectionalLightIntensity != 0.0)
        color += (cb_vDirectionalLightColor * glint) * light.visibility;

    float3 reflection = light.reflection * palette.z;
    float weight = ((1.0 - fade.y) * 0.5 + 0.5) * light.fresnel;
#if TERRAIN_WATER_UNDER_SURFACE
    return lerp(color, reflection, min(1.0, weight));
#else
    reflection = lerp(reflection, cb_vSkyColor.rgb, min(1.0, distance * 0.00025));
#if PS_SHADER_QUALITY_HIGH && SM_CLUSTERED
    float3 indirect = IndirectLight(screen);
    float average = dot(indirect, 1.0 / 3.0);
    indirect *= 1.25 * min(1.0, (distance + 1.5) * (1.0 / 6.0));
    reflection = lerp(reflection, indirect, 4.0 * (average * average));
#endif
    color = lerp(color, reflection, max(0.2, weight));
#if PS_SHADER_QUALITY_HIGH && SM_CLUSTERED
    float intensity = 3.0 * dot(indirect, 1.0 / 3.0);
    color = lerp(color, indirect, intensity * max(0.125, opacity));
#endif
    return color;
#endif
}

ForwardOutput ShadeWater(MaterialVaryings input)
{
    // input.screen addresses the light grid. The frame and depth lookups
    // use a fresh projection of the interpolated point.
    float4 clip = mul(cb_xViewToProjection, float4(input.viewPosition, 1));
    float3 screen = ProjectScreenUv(clip);
    float depth = WaterDepth(screen.z);
#if PS_PERM_TRANSPARANT_BEHIND || !TERRAIN_WATER_UNDER_SURFACE
    float sceneZ = tDepth.SampleLevel(PointClampClamp, screen.xy, 0).r;
#if PS_PERM_TRANSPARANT_BEHIND
    if (screen.z < sceneZ)
        discard;
#endif
#endif
    float distance = length(input.viewPosition);
    float4 fade = min(1.0, distance * float4(0.01, 0.001, 0.002, 0.0005));
    float3 view = normalize(-input.viewPosition);
    WaterWaves waves = ReadWaves(input, fade.xy);
    float3 ray = mul((float3x3)viewToWorld, reflect(-view, waves.normal));
    WaterLighting light = LightWater(input, view, waves.normal, ray, distance, depth, fade.xy);

    float2 frameUv = screen.xy;
    float lod = 0.0;
#if TERRAIN_WATER_UNDER_SURFACE
    float lookup = min(0.9, 1.0 - fade.x);
#else
    float originalDepth = WaterDepth(sceneZ);
    float3 shore = WaterViewPoint(input.screen.xy, originalDepth);
    float shoreHeight = input.worldPosition.z - mul(viewToWorld, float4(shore, 1)).z;
#if SM_DETAILED_LIGHTING && SM_CLUSTERED
    float2 refracted = RefractWater(screen.xy, depth, waves, view, fade.x);
    float refractedZ = tDepth.SampleLevel(PointClampClamp, refracted, 0).r;
    // If the displaced lookup hits geometry in front of the water, fall
    // back to the original sample with three extra levels of blur.
    float4 samplePoint = screen.z < refractedZ
        ? float4(3.0, screen.xy, sceneZ) : float4(0.0, refracted, refractedZ);
    frameUv = samplePoint.yz;
    sceneZ = samplePoint.w;
#endif
    float3 bed = WaterViewPoint(frameUv, WaterDepth(sceneZ));
    float3 worldBed = mul(viewToWorld, float4(bed, 1)).xyz;
    float height = input.worldPosition.z - worldBed.z;
    float separation = length(bed - input.viewPosition);
    float thickness = 0.5 * (separation + abs(height));
#if SM_DETAILED_LIGHTING && SM_CLUSTERED
    float blur = saturate((separation - 2.0) * (1.0 / 35.0));
    lod = cb_vRenderScale.x * (blur * 5.0 + samplePoint.x);
#endif
    float range = 10.0 + abs(10.0 * waves.fine.z);
    float attenuation = min(1.0, thickness / range + fade.z);
    float tilt = dot(waves.broad.xy, 1.0) * fade.x;
    float lookup = (1.0 - (0.02 + attenuation)) - tilt * 0.1;
#endif
    float4 tint = tDif.SampleLevel(LinearWrapClamp, float2(cb_fTimeOfDay, lookup), 0);
    float3 color = tint.rgb * light.irradiance;
#if PS_PERM_TRANSPARANT_SURFACE
    if (tint.a > 0.001)
    {
#if SM_DETAILED_LIGHTING && TERRAIN_WATER_UNDER_SURFACE
        float2 refracted = RefractWater(screen.xy, depth, waves, view, fade.x);
        float refractedZ = tDepth.SampleLevel(PointClampClamp, refracted, 0).r;
        frameUv = screen.z < refractedZ ? screen.xy : refracted;
        lod = 5.0 * (cb_vRenderScale.x * fade.x);
#endif
        float3 frame = tFrame.SampleLevel(LinearClampClamp, frameUv, lod).rgb;
#if SM_DETAILED_LIGHTING && !TERRAIN_WATER_UNDER_SURFACE
        frame += WaterCaustics(worldBed.xy, height) * frame;
#endif
        color = lerp(frame, color, tint.a);
    }
#endif
    color = WaterGlint(ray, color, light, distance, fade, screen.xy, tint.a);
#if !TERRAIN_WATER_UNDER_SURFACE
    float foam = ShoreFoam(shoreHeight, waves.fine.xy);
    float3 foamTint = min(max(0.75, tint.rgb), saturate((distance - 1.0) * 0.1));
    color += (foam * foamTint) * light.irradiance;
#endif
    color = lerp(color, input.fog.rgb, input.fog.a);
#if PS_PERM_TRANSPARANT_BEHIND
#if TERRAIN_WATER_UNDER_SURFACE
    float opacity = tint.a;
#else
    float opacity = max(1.2, 1.5 * (tint.a * light.sun));
#endif
    return AccumulateBehind(color * 0.5, opacity, screen.z, color * 0.5);
#else
    return WriteForward(color, 0.0, 1.0);
#endif
}
#endif
