#if (SM_SURFACE || PS_PERM_IMPOSTOR || SM_REFLECTION_PASS) && PS_ASG_TEX
// ASG stores coverage, gloss, glow and specular intensity in RGBA order.
float4 SampleAsg(MaterialVaryings input, float2 uv)
{
#if PS_CUSTOM_TILING
    uv *= vTextureTiling.y;
#endif
#if PS_TEXTURE_ARRAYS
    return taAsg.SampleBias(LinearWrapWrap_s, float3(uv, MaterialLayers(input).y), cb_fMipBias);
#else
    return tAsg.SampleBias(LinearWrapWrap_s, uv, cb_fMipBias);
#endif
}

float4 ReadAsg(MaterialVaryings input)
{
#if SM_FLOW
    FlowCoordinates flow = FlowUv(input.uv.xy);
    return lerp(SampleAsg(input, flow.first), SampleAsg(input, flow.second), flow.blend);
#elif PS_ASG_UV1
    return SampleAsg(input, input.detailUv);
#elif PS_SCROLL_MAP_UV0 && !PS_SHADER_QUALITY_LOW
    return SampleAsg(input, ScrollUv(input.uv.xy));
#else
    return SampleAsg(input, input.uv.xy);
#endif
}
#endif

#if (SM_SURFACE && !TERRAIN_WATER) || PS_PERM_IMPOSTOR
#if SM_CAP_UV && (!PS_PERM_IMPOSTOR || PS_MAT_CAP_DIF || PS_MAT_CAP_MASKED_GLOW)
float2 MaterialCapUv(float3 normal, float3 view)
{
#if PS_SPHERICAL_CAP
    float3 upper = normalize(float3(normal.xy, max(0.25, normal.z)));
    float3 direction = reflect(-view, upper);
    float diameter = 2.0 * length(float3(direction.xy, 1.0 + direction.z));
    return direction.xy / diameter + 0.5;
#else
    // Build the two cap axes in view space. The G-buffer shares the zxy
    // order with the octahedral projection.
    float inv = rcp(1.0 + view.z);
    float xy = (view.x * view.y) * inv;
    float3 right = float3(-view.x, 1.0 - (view.x * view.x) * inv, xy);
    float3 up = float3(-view.y, xy, 1.0 - (view.y * view.y) * inv);
#if PS_PERM_GBUFFER || PS_PERM_IMPOSTOR
    float2 uv = float2(dot(right, normal.zxy), dot(up, normal.zxy));
#else
    float2 uv = float2(dot(right.yzx, normal), dot(up.yzx, normal));
#endif
    return uv * 0.494 + 0.5;
#endif
}
#endif

#if SM_THICKNESS
// The distance to the opaque depth behind the surface is the second axis
// of the translucency lookup. Orthographic depth is already linear.
float2 TranslucentUv(MaterialVaryings input, float3 normal, float3 view)
{
    float facing = dot(view.zxy, normal.zxy);
    float3 ray = normalize(view - (facing + facing) * normal);
    float2 offset = ray.xy * translucent.fRefraction * input.screen.z;
    float perspective = 1.0 - cb_xViewToProjection._m33;
    float2 uv = offset * perspective + input.screen.xy;
    float depth = tDepth.Sample(LinearClampClamp_s, uv).r;
    float2 viewDepth = cb_xViewToProjection._m23 / (float2(depth, input.screen.z) + cb_xViewToProjection._m22);
    float separation = perspective != 0.0 ? viewDepth.x - viewDepth.y
        : (input.screen.z - depth) * cb_vInverseCameraRange.y;
    float push = dot(translucent.fPush.xx, normal.zz) - translucent.fPush;
    float thickness = 1.0 - saturate((separation + push) * translucent.fThicknessFactor);
    return float2(abs(facing), thickness);
}
#endif

#if PARALLAX_PLANE
float3 ParallaxLayer(MaterialVaryings input, float3 normal, float3 view, float thickness)
{
    float3 origin = input.planeOrigin.xyz;
    float3 planeNormal = normalize(lerp(origin, normal, parallaxPlane.fSurface));
    float2 axis = normalize(cross(planeNormal, float3(0, 1, 0)).xz);
    float3 center = origin + (origin - input.viewPosition) * parallaxPlane.fSurface;
    float facing = dot(planeNormal, view);
    float distance = dot(center, planeNormal) / min(-0.001, facing);
    float3 hit = view * distance - center;
    float2 uv = float2(dot(hit.xz, axis), hit.y) * parallaxPlane.fSizeFactor;
    uv += float2(input.planeOrigin.w, frac(cb_fTime * parallaxPlane.fScrollSpeed));
    float3 layer = tParallaxPlane.Sample(LinearWrapWrap_s, uv).rgb * (facing * facing);
#if SM_THICKNESS
    float surfaceFacing = dot(view.zxy, normal.zxy);
#else
    float surfaceFacing = dot(view, normal);
#endif
    return layer * ((surfaceFacing * surfaceFacing) * pow(1.0 - thickness, 5.0));
}
#endif

#if !PS_SET_PARAMS && !PS_NO_DIF_TEX && (!PS_TRANSLUCENT_MAP_DIF || PS_FBDRF_DIF)
float4 SampleDiffuse(MaterialVaryings input, float2 uv)
{
#if PS_CUSTOM_TILING && !SM_FLOW
    uv *= vTextureTiling.x;
#endif
#if PS_TEXTURE_ARRAYS
    return taDif.SampleBias(LinearWrapWrap_s, float3(uv, MaterialLayers(input).x), cb_fMipBias);
#else
    return tDif.SampleBias(LinearWrapWrap_s, uv, cb_fMipBias);
#endif
}

float4 ReadDiffuse(MaterialVaryings input, float3 normal, float3 view)
{
#if PS_FBDRF_DIF
    float light = dot(normal, cb_vDirectionalLightDirectionView);
#if SM_THICKNESS
    float facing = dot(view.zxy, normal.zxy);
#else
    float facing = dot(normal, view);
#endif
    float2 uv = float2(light * -0.5 + 0.5, facing);
    return SampleDiffuse(input, clamp(uv, 0.01, 0.99));
#elif PS_MAT_CAP_DIF
    return SampleDiffuse(input, MaterialCapUv(normal, view));
#elif SM_FLOW && !PS_DIF_UV1
    FlowCoordinates flow = FlowUv(input.uv.xy);
    return lerp(SampleDiffuse(input, flow.first), SampleDiffuse(input, flow.second), flow.blend);
#elif PS_SCROLL_MAP_UV1 && !PS_SHADER_QUALITY_LOW
    return SampleDiffuse(input, ScrollUv(input.detailUv));
#elif PS_SCROLL_MAP_UV0 && !PS_SHADER_QUALITY_LOW
    return SampleDiffuse(input, ScrollUv(input.uv.xy));
#elif PS_DIF_UV1
    return SampleDiffuse(input, input.detailUv);
#else
    return SampleDiffuse(input, input.uv.xy);
#endif
}
#endif

#if PS_MATERIAL_METAL && PS_METAL_REMAP_GLOSS_REFLECT
float2 RemapMetalResponse(float2 response)
{
    uint profile = cb_materialIndex.uIdx;
    float reflection = response.x * cb_profiles.arrMetal[profile].fReflectRangeRcp
                     + cb_profiles.arrMetal[profile].fReflectMin;
    float gloss = response.y * cb_profiles.arrMetal[profile].fGlossRangeRcp
                + cb_profiles.arrMetal[profile].fGlossMin;
    return float2(reflection, gloss);
}
#endif
#endif

#if SM_SURFACE
struct MaterialSurface
{
    float3 normal;
    float3 albedo;
    float glow;
    float specular;
    float gloss;
    float coverage;
#if SM_THICKNESS
    float thickness;
#endif
};

#if !TERRAIN_WATER
#if PS_LIGHT_CAP || PS_LIGHT_CAP_MASKED
float4 ApplyLightCap(MaterialVaryings input, float3 normal, float3 view, float4 color)
{
    float4 cap = tLightCap.Sample(LinearClampClamp_s, MaterialCapUv(normal, view));
#if PS_LIGHT_CAP_MASKED && !PS_GLOW_NEAR_FADE
    return lerp(float4(color.rgb, 0), cap, cap.a * color.a);
#elif PS_GLOW_NEAR_FADE
    float distanceFade = saturate((2.0 - input.viewPosition.z) / 12.0);
    float fade = lerp(distanceFade, 1.0, cb_fTodFactor);
    float glow = lerp(color.a, cap.a, cap.a);
    return float4(color.rgb, max(color.a, glow * fade) * fade);
#else
    return lerp(color, cap, cap.a);
#endif
}
#endif

MaterialSurface ReadSurface(MaterialVaryings input)
{
    MaterialSurface surface;
#if PS_SET_PARAMS
    surface.normal = MaterialNormal(input);
    surface.albedo = cb_offset.vDiffuse;
    surface.gloss = cb_offset.fGloss;
    surface.specular = cb_offset.fSpecular;
    surface.glow = cb_offset.fGlow;
    surface.coverage = cb_offset.fAlpha;
#else
    float3 view = normalize(-input.viewPosition);
#if PS_ASG_TEX
    float4 asg = ReadAsg(input);
    surface.coverage = asg.r;
    surface.gloss = asg.g;
    surface.glow = asg.b * MaterialTint(input).a;
    surface.specular = asg.a;
#if PS_ALPHA_CUTOFF
    if (surface.coverage < 0.5)
        discard;
#endif
#elif PS_AGS_TEX
    float4 ags = tAgs.SampleBias(LinearWrapWrap_s, input.uv.xy, cb_fMipBias);
    surface.specular = ags.b;
    surface.gloss = ags.g;
    surface.glow = ags.a * MaterialTint(input).a;
#else
    surface.specular = 0.0;
    surface.gloss = 0.0;
    surface.glow = 0.0;
#endif
#if TRANSFER_CUTOFF
    float distance = DissolveDistance(input);
    float inside = saturate((cb_dissolve.fLength - abs(distance)) * cb_dissolve.fRcpFade);
    float fade = pow(inside, cb_dissolve.fFadePower);
#endif

    surface.normal = MaterialNormal(input);
#if SM_THICKNESS
    float2 transmission = TranslucentUv(input, surface.normal, view);
    surface.thickness = transmission.y;
#endif
#if PS_NO_DIF_TEX
    float4 diffuse = 0.0;
#elif PS_TRANSLUCENT_MAP_DIF && !PS_FBDRF_DIF
    float4 diffuse = tDif.Sample(LinearClampClamp_s, transmission);
#else
    float4 diffuse = ReadDiffuse(input, surface.normal, view);
#endif
#if !PS_ASG_TEX
    surface.coverage = diffuse.a;
#if PS_ALPHA_CUTOFF
    if (surface.coverage < 0.5)
        discard;
#endif
#endif
#if PS_TRANSLUCENT_MAP_ADD
    diffuse += tTranslucentMap.Sample(LinearClampClamp_s, transmission);
#endif
#if PS_PAINT_GRADIENT_MAP
    diffuse.rgb = UnpackPaint(input.accentColor).rgb;
#endif
#if PS_MAT_CAP_MASKED || PS_MAT_CAP_MASKED_GLOW
    float2 capUv = MaterialCapUv(surface.normal, view);
    float3 cap = tMatCap.Sample(LinearClampClamp_s, capUv).rgb;
    diffuse.rgb = lerp(diffuse.rgb, cap, asg.b);
#if PS_MAT_CAP_MASKED
    surface.glow = 0.0;
#endif
#endif
#if PS_GRADIENT_MAP
    surface.albedo = lerp(vGradientBegin.rgb, vGradientEnd.rgb, diffuse.r);
#elif PS_NO_COLOR_BLEND
    surface.albedo = diffuse.rgb;
#else
    surface.albedo = lerp(MaterialTint(input).rgb, diffuse.rgb, diffuse.a);
#endif
#if PS_MATERIAL_SKIN
    surface.albedo *= cb_profiles.arrSkin[vPaletteIndices.x].vSkinColor.rgb;
#if PS_SHADER_QUALITY_LOW && PS_PERM_GBUFFER
    float thickness = tThickness.Sample(LinearWrapWrap_s, input.uv.xy).r;
    surface.albedo += (cb_profiles.arrSkin[vPaletteIndices.x].vSubdermalColor.rgb * thickness) * 1.2;
#endif
#endif
#if PS_AGS_TEX
    surface.albedo *= 1.0 + ags.r;
#endif
#if PS_AO_TEX && !(PS_NO_COLOR_BLEND && PS_NO_DIF_TEX)
    surface.albedo *= tAo.SampleBias(LinearWrapWrap_s, input.detailUv, cb_fMipBias).r;
#endif
#if SM_GRUNGE
    float mask = GrungeMask(input.worldPosition);
    float2 response = GrungeResponse(float2(surface.specular, surface.gloss), mask);
    surface.specular = response.x;
    surface.gloss = response.y;
#if PS_GRUNGE_COLOR_ADD
    surface.albedo = lerp(surface.albedo, cb_grunge.vColor, mask);
#else
    surface.albedo = lerp(surface.albedo, surface.albedo * cb_grunge.vColor, mask);
#endif
#if PS_GRUNGE_AO
    float occlusion = 1.0 + mask * -cb_grunge.fAo;
#if TRANSFER_OCCLUSION
    occlusion *= input.occlusion;
#endif
    surface.albedo *= occlusion;
#endif
#elif TRANSFER_OCCLUSION && !PS_MATERIAL_FOILAGED
    surface.albedo *= input.occlusion;
#endif
#if PS_GLOBAL_PULSE
    surface.glow *= cb_fGlobalPulse;
#endif
#if PARALLAX_PLANE
#if SM_THICKNESS
    surface.albedo += ParallaxLayer(input, surface.normal, view, surface.thickness);
#else
    surface.albedo += ParallaxLayer(input, surface.normal, view, 0.0);
#endif
#endif
#if PS_LIGHT_CAP || PS_LIGHT_CAP_MASKED
    float4 lit = ApplyLightCap(input, surface.normal, view, float4(surface.albedo, surface.glow));
    surface.albedo = lit.rgb;
    surface.glow = lit.a;
#endif
#if TRANSFER_CUTOFF
    float4 edge = lerp(cb_dissolve.vStartColor, cb_dissolve.vEndColor, fade);
    surface.albedo = lerp(edge.rgb, surface.albedo, fade);
    surface.glow = lerp(edge.a, surface.glow, fade);
#endif
#if PS_MATERIAL_METAL && PS_METAL_REMAP_GLOSS_REFLECT
    float2 metal = RemapMetalResponse(float2(surface.specular, surface.gloss));
    surface.specular = metal.x;
    surface.gloss = metal.y;
#endif
#endif
    return surface;
}
#endif
#endif
