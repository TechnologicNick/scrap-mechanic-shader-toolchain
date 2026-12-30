#if !TERRAIN_WATER && (SM_SURFACE || PS_PERM_IMPOSTOR || PS_PERM_VISUALIZATION || SM_REFLECTION_PASS || SM_LASER_PASS)
#if PS_NOR_D_TEX && PS_NOR_D_UV1
// The second UV set can rotate independently. Derive its U direction in
// screen space from the position and UV gradients, then rotate the detail XY.
float2 OrientDetailNormal(MaterialVaryings input, float2 detail)
{
    float3 n = normalize(input.normal);
    float3 dx = ddx_coarse(-input.viewPosition);
    float3 dy = ddy_coarse(-input.viewPosition);
    float duDx = ddx_coarse(input.detailUv.x);
    float duDy = ddy_coarse(input.detailUv.x);
    float2 u = cross(dy, n).xy * duDx + cross(n, dx).xy * duDy;
    // The game tests the component sum, so opposite components cancel.
    bool oriented = dot(u, 1.0) != 0.0;
    float angle = atan2(u.y, u.x);
    float s, c;
    sincos(angle, s, c);
    float2 rotated = mul(float2x2(c, -s, s, c), detail);
    return oriented ? rotated : detail;
}
#endif

#if (PS_SCROLL_MAP_UV0 || (PS_SCROLL_MAP_UV1 && !PS_PERM_VISUALIZATION)) && !PS_SHADER_QUALITY_LOW
float2 ScrollUv(float2 uv)
{
    float2 encoded = tScrollMap.Sample(LinearWrapWrap, uv);
#if PS_PERM_VISUALIZATION
    float2 speed = encoded == (128.0 / 255.0) ? 0.0 : encoded * 2.0 - 1.0;
#else
    encoded = encoded == (128.0 / 255.0) ? 0.5 : encoded;
    float2 speed = encoded * 2.0 - 1.0;
#endif
    return uv - speed * frac(cb_scroll_map.fScrollSpeed * cb_fTime);
}
#endif

#if PS_NOR_TEX
float2 ReadNormalMap(MaterialVaryings input)
{
#if PS_NOR_UV1
    float2 uv = input.detailUv;
#else
    float2 uv = input.uv.xy;
#endif
#if PS_CUSTOM_TILING
    uv *= vTextureTiling.z;
#endif
#if PS_SCROLL_MAP_UV0 && !PS_SHADER_QUALITY_LOW
    uv = ScrollUv(uv);
#endif
#if SM_CLUTTER
    return tNor.SampleBias(LinearClampClamp, uv, cb_fMipBias).xy;
#elif PS_TEXTURE_ARRAYS
    float3 address = float3(uv, MaterialLayers(input).z);
    return taNor.SampleBias(LinearWrapWrap, address, cb_fMipBias).xy;
#elif SM_FLOW && !PS_NOR_UV1
    FlowCoordinates flow = FlowUv(uv);
    float2 a = tNor.SampleBias(LinearWrapWrap, flow.first, cb_fMipBias).xy;
    float2 b = tNor.SampleBias(LinearWrapWrap, flow.second, cb_fMipBias).xy;
    return lerp(a, b, flow.blend);
#else
    return tNor.SampleBias(LinearWrapWrap, uv, cb_fMipBias).xy;
#endif
}

float3 TangentNormal(MaterialVaryings input)
{
    // Decode the observed scale of 2 * (254 / 255).
    float2 xy = ReadNormalMap(input) * (508.0 / 255.0) - 1.0;
    float z = sqrt(max(0.0, 1.0 - dot(xy, xy)));
#if PS_NOR_D_TEX
#if PS_NOR_D_UV1
    float2 detailUv = input.detailUv;
#else
    float2 detailUv = input.uv.xy;
#endif
#if PS_CUSTOM_TILING
    detailUv *= vTextureTiling.w;
#endif
    float2 detail = tNorD.SampleBias(LinearWrapWrap, detailUv, cb_fMipBias).xy;
#if PS_NOR_D_UV1
    xy += OrientDetailNormal(input, detail * (508.0 / 255.0) - 1.0);
#else
    xy = detail * (508.0 / 255.0) + xy - 1.0;
#endif
#endif
    return float3(xy, z);
}
#endif

float3 MaterialNormal(MaterialVaryings input)
{
#if PS_NOR_TEX
#if PS_BEND_GBUFFER_NORMAL && !PS_PERM_CHARACTER_ICON
    // Rebuild the decal basis from the normal already in the G-buffer.
    float2 xy = tGbufferNormal.Sample(PointClampClamp, input.screen.xy).xy * 2.0 - 1.0;
    float z = 1.0 - abs(xy.x) - abs(xy.y);
    float fold = saturate(-z);
    xy += xy >= 0.0 ? -fold : fold;
    float3 underlying = normalize(float3(z, xy)).yzx;
    float3 tangent = cross(underlying, input.bitangent);
    float3 bitangent = cross(underlying, input.tangent);
    tangent *= sign(dot(input.tangent.zxy, tangent.zxy));
    bitangent *= sign(dot(input.bitangent.zxy, bitangent.zxy));
    float3x3 basis = float3x3(tangent, bitangent, underlying);
#elif SM_CLUTTER
    float3x3 basis = float3x3(normalize(input.tangent), normalize(input.bitangent), normalize(input.normal));
#else
    float3x3 basis = float3x3(input.tangent, input.bitangent, input.normal);
#endif
    // The constructor fills rows. Each column of the transform is one basis vector.
    float3 normal = mul(transpose(basis), TangentNormal(input));
#if PS_FLIP_BACKFACE_NORMALS
    // Two-sided materials normalize both before and after the face selection.
    normal = normalize(normal);
#endif
#else
    float3 normal = input.normal;
#endif
#if PS_FLIP_BACKFACE_NORMALS
    normal = input.frontFace ? normal : -normal;
#endif
    return normalize(normal);
}
#endif

#if SM_CAP_UV && (SM_SURFACE || PS_PERM_IMPOSTOR) && (!PS_PERM_IMPOSTOR || PS_MAT_CAP_DIF || PS_MAT_CAP_MASKED_GLOW)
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
    float2 diagonal = 1.0 - (view.xy * view.xy) * inv;
    float3 right = float3(-view.x, diagonal.x, xy);
    float3 up = float3(-view.y, xy, diagonal.y);
#if PS_PERM_GBUFFER || PS_PERM_IMPOSTOR
    float2 uv = float2(dot(right, normal.zxy), dot(up, normal.zxy));
#else
    float2 uv = float2(dot(right.yzx, normal), dot(up.yzx, normal));
#endif
    return uv * 0.494 + 0.5;
#endif
}
#endif
