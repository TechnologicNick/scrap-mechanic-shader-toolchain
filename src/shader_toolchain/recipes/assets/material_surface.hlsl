#if (SM_SURFACE || PS_PERM_IMPOSTOR || SM_REFLECTION_PASS) && PS_ASG_TEX
// ASG stores coverage, gloss, glow and specular intensity in RGBA order.
float4 SampleAsg(MaterialVaryings input, float2 uv)
{
#if PS_CUSTOM_TILING && !SM_FLOW
    uv *= vTextureTiling.y;
#endif
#if PS_TEXTURE_ARRAYS
    return taAsg.SampleBias(LinearWrapWrap, float3(uv, MaterialLayers(input).y), cb_fMipBias);
#else
    return tAsg.SampleBias(LinearWrapWrap, uv, cb_fMipBias);
#endif
}

float4 ReadAsg(MaterialVaryings input)
{
#if SM_FLOW
    FlowCoordinates flow = FlowUv(input.uv.xy);
#if PS_CUSTOM_TILING
    flow.first *= vTextureTiling.y;
    flow.second *= vTextureTiling.y;
#endif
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
#if SM_THICKNESS
// Trace the reflected view direction to the opaque depth behind this surface.
// Perspective depth needs projection inversion. Orthographic depth is linear.
float TranslucentThickness(MaterialVaryings input, float3 normal, float3 view)
{
    float perspective = 1.0 - cb_xViewToProjection._m33;
    float3 ray = normalize(reflect(view, normal));
    float2 offset = ray.xy * translucent.fRefraction * input.screen.z;
    float2 uv = offset * perspective + input.screen.xy;
    float depth = tDepth.Sample(LinearClampClamp, uv).r;
    bool projected = bool(perspective);
    float2 viewDepth = cb_xViewToProjection._m23
        / (float2(depth, input.screen.z) + cb_xViewToProjection._m22);
    float separation = projected ? viewDepth.x - viewDepth.y
        : (input.screen.z - depth) * cb_vInverseCameraRange.y;
    float push = dot(translucent.fPush.xx, normal.zz) - translucent.fPush;
    return 1.0 - saturate((separation + push) * translucent.fThicknessFactor);
}

float2 TranslucentUv(float3 normal, float3 view, float thickness)
{
    // Both sides use the same incidence angle.
    return float2(abs(dot(view, normal)), thickness);
}
#endif

#if PARALLAX_PLANE
float3 ParallaxLayer(MaterialVaryings input, float3 normal, float3 view, float thickness)
{
    float3 origin = input.planeOrigin.xyz;
    float3 center = origin + (origin - input.viewPosition) * parallaxPlane.fSurface;
    float3 planeNormal = normalize(lerp(origin, normal, parallaxPlane.fSurface));
    float2 axis = normalize(cross(planeNormal, float3(0, 1, 0)).xz);
    float facing = dot(planeNormal, view);
    float distance = dot(center, planeNormal) / min(-0.001, facing);
    float3 hit = view * distance - center;

    float surfaceFacing = dot(view, normal);
    float visibility = surfaceFacing * surfaceFacing;
    float2 uv;
    uv.x = dot(hit.xz, axis) * parallaxPlane.fSizeFactor + input.planeOrigin.w;
    uv.y = hit.y * parallaxPlane.fSizeFactor + frac(cb_fTime * parallaxPlane.fScrollSpeed);
    float3 layer = tParallaxPlane.Sample(LinearWrapWrap, uv).rgb * (facing * facing);
    return layer * (visibility * pow(1.0 - thickness, 5.0));
}
#endif

#if !PS_SET_PARAMS && !PS_NO_DIF_TEX && (!PS_TRANSLUCENT_MAP_DIF || PS_FBDRF_DIF)
float4 SampleDiffuse(MaterialVaryings input, float2 uv)
{
#if PS_CUSTOM_TILING && !SM_FLOW
    uv *= vTextureTiling.x;
#endif
#if PS_TEXTURE_ARRAYS
    return taDif.SampleBias(LinearWrapWrap, float3(uv, MaterialLayers(input).x), cb_fMipBias);
#else
    return tDif.SampleBias(LinearWrapWrap, uv, cb_fMipBias);
#endif
}

float4 ReadDiffuse(MaterialVaryings input, float3 normal, float3 view)
{
#if PS_FBDRF_DIF
    float light = dot(normal, cb_vDirectionalLightDirectionView) * -0.5 + 0.5;
    float facing = dot(normal, view);
    float2 uv = float2(light, facing);
    return SampleDiffuse(input, clamp(uv, 0.01, 0.99));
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
struct MaterialResponse
{
#if PS_MATERIAL_FOILAGED && PS_PERM_GBUFFER
    float occlusion;
#endif
    // Keep the ASG sample order after separating coverage. FXC uses the
    // returned field order to pack channels live across the dissolve test.
    float gloss;
    float glow;
    float specular;
};

struct MaterialSurface
{
    float3 normal;
    float3 albedo;
    float coverage;
    float thickness;
    MaterialResponse response;
};

#if !TERRAIN_WATER
#if PS_LIGHT_CAP || PS_LIGHT_CAP_MASKED
float4 ApplyLightCap(MaterialVaryings input, float2 capUv, float4 color)
{
    float4 cap = tLightCap.Sample(LinearClampClamp, capUv);
#if PS_LIGHT_CAP_MASKED && !PS_GLOW_NEAR_FADE
    return lerp(float4(color.rgb, 0), cap, cap.a * color.a);
#elif PS_GLOW_NEAR_FADE
    float glow = lerp(color.a, cap.a, cap.a);
    float distanceFade = saturate((2.0 - input.viewPosition.z) / 12.0);
    float fade = lerp(distanceFade, 1.0, cb_fTodFactor);
    return float4(color.rgb, max(color.a, glow * fade) * fade);
#else
    return lerp(color, cap, cap.a);
#endif
}
#endif

#if !PS_SET_PARAMS
float3 MaterialAlbedo(MaterialVaryings input, float4 diffuse)
{
#if PS_GRADIENT_MAP
    return lerp(vGradientBegin.rgb, vGradientEnd.rgb, diffuse.r);
#elif PS_NO_COLOR_BLEND
    return diffuse.rgb;
#else
    return lerp(MaterialTint(input).rgb, diffuse.rgb, diffuse.a);
#endif
}
#endif

#if PS_AGS_TEX
// Mesh decals take coverage from the diffuse texture. AGS contains an
// albedo boost, gloss, specular intensity and glow, in that order.
MaterialResponse ReadAgsDecal(MaterialVaryings input, out float3 normal,
                              out float3 albedo, out float coverage)
{
    MaterialResponse response;
    float4 ags = tAgs.SampleBias(LinearWrapWrap, input.uv.xy, cb_fMipBias);
    float albedoGain = 1.0 + ags.r;
    response.specular = ags.b;
    response.gloss = ags.g;

    // Cutout decals evaluate the normal map only after the coverage test.
#if !PS_ALPHA_CUTOFF
    normal = MaterialNormal(input);
#endif
    float4 diffuse = SampleDiffuse(input, input.uv.xy);
    coverage = diffuse.a;
#if PS_ALPHA_CUTOFF
    if (coverage < 0.5)
        discard;
#endif
    albedo = MaterialAlbedo(input, diffuse) * albedoGain;
    response.glow = ags.a * MaterialTint(input).a;
#if PS_ALPHA_CUTOFF
    normal = MaterialNormal(input);
#endif
    return response;
}
#endif

#if SM_GRUNGE
void ApplyGrunge(MaterialVaryings input, inout float3 albedo, inout MaterialResponse material)
{
    float mask = GrungeMask(input.worldPosition);
#if PS_GRUNGE_COLOR_ADD
    albedo += (cb_grunge.vColor - albedo) * mask;
#else
    albedo = lerp(albedo, albedo * cb_grunge.vColor, mask);
#endif
#if PS_GRUNGE_AO
    // The multiply-add negates the AO coefficient before multiplication.
    float occlusion = 1.0 + mask * -cb_grunge.fAo;
#endif
    float2 response = GrungeResponse(float2(material.specular, material.gloss), mask);
    material.specular = response.x;
    material.gloss = response.y;
#if PS_GRUNGE_AO
#if TRANSFER_OCCLUSION
    occlusion *= input.occlusion;
#endif
    albedo *= occlusion;
#endif
}
#endif

// Return the lighting channels together. FXC keeps these values live across
// both the texture cutout and the dissolve discard in the original passes.
MaterialResponse SampleSurface(MaterialVaryings input, out float3 normal, out float3 albedo,
                               out float coverage, out float thickness)
{
    MaterialResponse response;
    thickness = 0.0;
#if PS_SET_PARAMS
    normal = MaterialNormal(input);
    albedo = cb_offset.vDiffuse;
    response.gloss = cb_offset.fGloss;
    response.specular = cb_offset.fSpecular;
    response.glow = cb_offset.fGlow;
    coverage = cb_offset.fAlpha;
#elif PS_AGS_TEX
    response = ReadAgsDecal(input, normal, albedo, coverage);
#else
    float3 view = normalize(-input.viewPosition);
#if PS_ASG_TEX
    float4 asg = ReadAsg(input);
    coverage = asg.r;
    response.gloss = asg.g;
    response.glow = asg.b * MaterialTint(input).a;
    response.specular = asg.a;
#if PS_ALPHA_CUTOFF
    if (coverage < 0.5)
        discard;
#endif
#else
    response.specular = 0.0;
    response.gloss = 0.0;
    response.glow = 0.0;
#endif
#if TRANSFER_CUTOFF
    float distance = DissolveDistance(input);
    float inside = saturate((cb_dissolve.fLength - abs(distance)) * cb_dissolve.fRcpFade);
    float fade = pow(inside, cb_dissolve.fFadePower);
#endif

    normal = MaterialNormal(input);
#if SM_CAP_UV
    float2 capUv = MaterialCapUv(normal, view);
#endif
#if SM_THICKNESS
    thickness = TranslucentThickness(input, normal, view);
#endif
#if PS_NO_DIF_TEX
    float4 diffuse = 0.0;
#elif PS_TRANSLUCENT_MAP_DIF && !PS_FBDRF_DIF
    float4 diffuse = tDif.Sample(LinearClampClamp,
        TranslucentUv(normal, view, thickness));
#elif PS_MAT_CAP_DIF && !PS_FBDRF_DIF
    float4 diffuse = SampleDiffuse(input, capUv);
#else
    float4 diffuse = ReadDiffuse(input, normal, view);
#endif
#if !PS_ASG_TEX
    coverage = diffuse.a;
#if PS_ALPHA_CUTOFF
    if (coverage < 0.5)
        discard;
#endif
#endif
#if PS_TRANSLUCENT_MAP_ADD
    diffuse += tTranslucentMap.Sample(LinearClampClamp,
        TranslucentUv(normal, view, thickness));
#endif
#if PS_PAINT_GRADIENT_MAP
    diffuse.rgb = UnpackPaint(input.accentColor).rgb;
#endif
#if PS_MAT_CAP_MASKED || PS_MAT_CAP_MASKED_GLOW
    float3 cap = tMatCap.Sample(LinearClampClamp, capUv).rgb;
    diffuse.rgb = lerp(diffuse.rgb, cap, asg.b);
#if PS_MAT_CAP_MASKED
    response.glow = 0.0;
#endif
#endif
    albedo = MaterialAlbedo(input, diffuse);
#if PS_MATERIAL_SKIN
#if PS_SHADER_QUALITY_LOW && PS_PERM_GBUFFER
    float skinThickness = tThickness.Sample(LinearWrapWrap, input.uv.xy).r;
    float3 subsurface = (cb_profiles.arrSkin[vPaletteIndices.x].vSubdermalColor.rgb * skinThickness) * 1.2;
#else
    float3 subsurface = 0.0;
#endif
    albedo = albedo * cb_profiles.arrSkin[vPaletteIndices.x].vSkinColor.rgb + subsurface;
#endif
#if PS_AO_TEX && !(PS_NO_COLOR_BLEND && PS_NO_DIF_TEX)
    albedo *= tAo.SampleBias(LinearWrapWrap, input.detailUv, cb_fMipBias).r;
#endif
#if SM_GRUNGE
    ApplyGrunge(input, albedo, response);
#elif TRANSFER_OCCLUSION && !PS_MATERIAL_FOILAGED
    albedo *= input.occlusion;
#endif
#if PS_GLOBAL_PULSE
    response.glow *= cb_fGlobalPulse;
#endif
#if PARALLAX_PLANE
    albedo += ParallaxLayer(input, normal, view, thickness);
#endif
#if PS_LIGHT_CAP || PS_LIGHT_CAP_MASKED
    float4 lit = ApplyLightCap(input, capUv, float4(albedo, response.glow));
    albedo = lit.rgb;
    response.glow = lit.a;
#endif
#if TRANSFER_CUTOFF
    float4 edge = lerp(cb_dissolve.vStartColor, cb_dissolve.vEndColor, fade);
    albedo = lerp(edge.rgb, albedo, fade);
    response.glow = lerp(edge.a, response.glow, fade);
#endif
#endif
#if PS_MATERIAL_FOILAGED && PS_PERM_GBUFFER
    // Foliage carries vertex occlusion in the G-buffer instead of darkening its albedo.
    response.occlusion = input.occlusion;
#endif
    return response;
}

void ReadSurface(MaterialVaryings input, out MaterialSurface surface)
{
    surface.response = SampleSurface(input, surface.normal, surface.albedo,
                                     surface.coverage, surface.thickness);
}
#endif
#endif
