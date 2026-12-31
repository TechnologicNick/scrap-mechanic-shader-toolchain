// A slant is a wedge with integer block dimensions between 1 and 8.
// The mesh supplies two edge directions and the face and tangent indices.
struct SlantVertex
{
    float3 position : POSITION;
    uint3 edges : ORIENT;
    uint2 face : INDICES;
    float2 uv : TEXCOORD0;
#if VS_FULL_TRANSFORM
    float4 rowX : LTW0;
    float4 rowY : LTW1;
    float4 rowZ : LTW2;
    uint paint : COLOR;
    uint layerAndSize : TEXTURE_INDEX_SIZE_XYZ;
#else
    int gridX : POSX;
    int gridY : POSY;
    int gridZ : POSZ;
    uint parentAndShake : TRANSFORMINDEX_SHAKE;
    uint paintAndWidth : COLOR_SIZE_X;
    uint sizeYZ : SIZE_YZ;
    uint layer : TEXTUREINDEX;
    uint rotation : ROTATION;
#endif
    uint vertexId : SV_VertexID;
    uint instanceId : SV_InstanceID;
};

static const float3 directions[10] = {
    float3(0, 0, -1), float3(0, -1, 0), float3(-1, 0, 0),
    float3(1, 0, 0), float3(0, 1, 0), float3(0, 0, 1),
    float3(0, -0.7071, 0.7071), float3(0, 0.7071, -0.7071), float3(0, 0.7071, 0.7071),
    float3(0, 0, 0)
};

float3 ExpandSlant(SlantVertex vertex, out uint3 size, out uint layer)
{
    // Edge axis and truncated reciprocals use the original table precision.
    uint axis[6] = {2, 1, 0, 0, 1, 2};
    float inverse[8] = {1, 0.5, 0.3333, 0.25, 0.2, 0.1666, 0.1428, 0.125};

    float3 position = vertex.position;
    uint3 edges = vertex.edges;
#if VS_FULL_TRANSFORM
    uint word = vertex.layerAndSize;
    layer = word & 255;
    size = uint3(word >> 24, (word >> 16) & 255, (word >> 8) & 255);
#else
    layer = vertex.layer;
    size = uint3(vertex.paintAndWidth & 255, (vertex.sizeYZ >> 4) & 15, vertex.sizeYZ & 15);
#endif

    // At row a, column b (one-based), sin(theta) = b / length(float2(a, b)).
    static const float sine[64] = {
        0.7071, 0.8944, 0.9487, 0.9701, 0.9806, 0.9864, 0.9899, 0.9923,
        0.4472, 0.7071, 0.8321, 0.8944, 0.9285, 0.9487, 0.9615, 0.9701,
        0.3162, 0.5547, 0.7071, 0.8000, 0.8575, 0.8944, 0.9191, 0.9363,
        0.2425, 0.4472, 0.6000, 0.7071, 0.7809, 0.8321, 0.8682, 0.8944,
        0.1961, 0.3714, 0.5145, 0.6247, 0.7071, 0.7682, 0.8137, 0.8480,
        0.1644, 0.3162, 0.4472, 0.5547, 0.6402, 0.7071, 0.7593, 0.8000,
        0.1414, 0.2747, 0.3939, 0.4961, 0.5812, 0.6508, 0.7071, 0.7526,
        0.1240, 0.2425, 0.3511, 0.4472, 0.5300, 0.6000, 0.6585, 0.7071
    };

    float3 u = directions[edges.x];
    float3 v = directions[edges.y];
    float border = cb_fBorderSize;
    if (edges.z == 0)
    {
        float3 scale = float3(inverse[size.x - 1], inverse[size.y - 1], inverse[size.z - 1]);
        return position + ((u * scale) * border + (v * scale) * border);
    }
    else
    {
        uint a = size[axis[edges.x]];
        uint b = size[axis[edges.y]];
        float sinTheta = sine[(a - 1) * 8 + (b - 1)];
        float invA = inverse[a - 1];
        float invB = inverse[b - 1];
        float cosTheta = (float(a) * invB) * sinTheta;
        float extension = border * cosTheta + border;
        // Resolve the extended border along the two mesh edges.
        float run = extension * cosTheta;
        float rise = extension * sinTheta;
        float alongU = (run * a * invB + rise) * invA;
        float alongV = border * invB;
        return position + (u * alongU + v * alongV);
    }
}

#if VS_SLANT_BLOCK
float2 SlantUv(float3 cell, uint face, uint3 size)
{
    // Slope length divided by Y and Z respectively. The table is indexed
    // by Z (row) and Y (column) and rounds both ratios to four decimals.
    static const float2 stretch[64] = {
        float2(1.4142, 1.4142), float2(1.1180, 2.2361), float2(1.0541, 3.1623), float2(1.0308, 4.1231),
        float2(1.0198, 5.0990), float2(1.0138, 6.0828), float2(1.0102, 7.0711), float2(1.0078, 8.0623),
        float2(2.2361, 1.1180), float2(1.4142, 1.4142), float2(1.2019, 1.8028), float2(1.1180, 2.2361),
        float2(1.0770, 2.6926), float2(1.0541, 3.1623), float2(1.0400, 3.6401), float2(1.0308, 4.1231),
        float2(3.1623, 1.0541), float2(1.8028, 1.2019), float2(1.4142, 1.4142), float2(1.2500, 1.6667),
        float2(1.1662, 1.9437), float2(1.1180, 2.2361), float2(1.0880, 2.5386), float2(1.0680, 2.8480),
        float2(4.1231, 1.0308), float2(2.2361, 1.1180), float2(1.6667, 1.2500), float2(1.4142, 1.4142),
        float2(1.2806, 1.6008), float2(1.2019, 1.8028), float2(1.1518, 2.0156), float2(1.1180, 2.2361),
        float2(5.0990, 1.0198), float2(2.6926, 1.0770), float2(1.9437, 1.1662), float2(1.6008, 1.2806),
        float2(1.4142, 1.4142), float2(1.3017, 1.5620), float2(1.2289, 1.7205), float2(1.1792, 1.8868),
        float2(6.0828, 1.0138), float2(3.1623, 1.0541), float2(2.2361, 1.1180), float2(1.8028, 1.2019),
        float2(1.5620, 1.3017), float2(1.4142, 1.4142), float2(1.3171, 1.5366), float2(1.2500, 1.6667),
        float2(7.0711, 1.0102), float2(3.6401, 1.0400), float2(2.5386, 1.0880), float2(2.0156, 1.1518),
        float2(1.7205, 1.2289), float2(1.5366, 1.3171), float2(1.4142, 1.4142), float2(1.3288, 1.5186),
        float2(8.0623, 1.0078), float2(4.1231, 1.0308), float2(2.8480, 1.0680), float2(2.2361, 1.1180),
        float2(1.8868, 1.1792), float2(1.6667, 1.2500), float2(1.5186, 1.3288), float2(1.4142, 1.4142)
    };

    // Use the longer leg of the wedge to texture the diagonal face.
    float2 uv = 0;
    if (face == 8)
    {
        float2 scale = stretch[(size.z - 1) * 8 + (size.y - 1)];
        bool alongY = size.y >= size.z;
        [branch] if (alongY)
            uv.y = cell.y * scale.x;
        else
            uv = float2(-cell.x, cell.z * scale.y);

        // FXC merges the tests. Writing the unchanged X last lets the
        // stretch multiply write directly to the Y output.
        [branch] if (alongY)
            uv.x = cell.x;
    }
    else
    {
        if (face == 2) uv = -cell.zy;
        if (face == 3) uv = float2(cell.z, -cell.y);
        if (face == 1) uv = cell.xz;
        if (face == 0) uv = cell.xy * float2(-1, 1);
    }
    return uv;
}
#endif

#if TRANSFER_NORMAL || VS_DEPTH_PUSH_BACKSIDE
struct SlantFrame
{
    float3 normal;
#if TRANSFER_TANGENTS
    float3 tangent;
#endif
};

SlantFrame GetSlantFrame(uint2 face, uint3 size)
{
    SlantFrame frame;
#if TRANSFER_TANGENTS
    float3 tangent = directions[face.y];
    frame.tangent = tangent;
#endif
    // Derive the diagonal normal from the three corners of the stretched face.
    [flatten] if (face.x == 8)
    {
        float3 base = float3(0, size.y, 0);
        float3 top = float3(size.xy, 0);
        float3 toe = float3(size.x, 0, size.z);
        frame.normal = normalize(-cross(top - base, toe - base));
#if TRANSFER_TANGENTS && VS_SLANT_BLOCK
        frame.tangent = size.y >= size.z ? -tangent : tangent;
#endif
    }
    else
    {
        frame.normal = directions[face.x];
    }
    return frame;
}
#endif

MaterialVaryings mainVS(SlantVertex vertex)
{
    uint3 size;
    uint layer;
    float3 local = ExpandSlant(vertex, size, layer);
#if VS_FULL_TRANSFORM
    uint paint = vertex.paint;
    float4x4 placement = float4x4(vertex.rowX, vertex.rowY, vertex.rowZ, float4(0, 0, 0, 1));
#else
    uint paint = vertex.paintAndWidth;
    float3 grid = float3(vertex.gridX, vertex.gridY, vertex.gridZ);
    float3 right = directions[vertex.rotation & 15];
    float3 up = directions[(vertex.rotation >> 4) & 15];
    float3 forward = normalize(cross(up, right));
    float3 scale = float3(size) * 0.25 + 0.00004;
    float4x4 object = transpose(float4x4(float4(right * scale.x, 0), float4(forward * scale.y, 0),
                                       float4(up * scale.z, 0), float4(grid * 0.125, 1)));
    uint parent = vertex.parentAndShake & 1023;
    float4x4 placement = mul(transformArray[parent], object);
#endif

#if TRANSFER_UV0 && VS_SLANT_BLOCK
    // Project the unshaken block onto the texture grid in block units.
    float3 cell = local * float3(size);
#if !VS_FULL_TRANSFORM
    cell += mul(float3x3(right, forward, up), grid * 0.5);
#endif
#endif

    float4 world = mul(placement, float4(local, 1));
#if !VS_FULL_TRANSFORM
    float shake = float((vertex.parentAndShake >> 10) & 63) / 63.0;
    world.xyz += cb_vShake * shake;
#endif

    MaterialVaryings result;
#if TRANSFER_NORMAL || VS_DEPTH_PUSH_BACKSIDE
    float3x3 basis = (float3x3)mul(worldToView, placement);
#endif
    float3 view = mul(worldToView, world).xyz;
#if TRANSFER_UV0
#if VS_SLANT_BLOCK
    result.uv.z = layer;
    result.uv.xy = SlantUv(cell, vertex.face.x, size);
#else
    result.uv = vertex.uv;
#endif
#endif
#if TRANSFER_COLOR
#if VS_PICKING_BUFFER
    result.color = PickingColor(parent);
#else
    result.color = float4(UnpackPaint(paint).rgb, 1);
#endif
#endif
#if TRANSFER_NORMAL || VS_DEPTH_PUSH_BACKSIDE
    SlantFrame frame = GetSlantFrame(vertex.face, size);
    float3 normal = normalize(mul(basis, frame.normal));
#if VS_DEPTH_PUSH_BACKSIDE
    view = PushBackFace(view, normal, 0.0004);
#endif
#if TRANSFER_NORMAL
    result.normal = normal;
#endif
#if TRANSFER_TANGENTS
    result.tangent = normalize(mul(basis, frame.tangent));
    result.bitangent = normalize(cross(normal, result.tangent));
#endif
#endif
    result.position = mul(cb_xViewToProjection, float4(view, 1));
#if TRANSFER_VIEW_POSITION
    result.viewPosition = view;
#endif
#if TRANSFER_SCREEN_UV
    result.screen = ProjectScreenUv(result.position);
#endif
#if TRANSFER_FOG_COLOR
    result.fog = VertexFog(view, world.z);
#endif
    return result;
}
