// SM_BINDINGS_BEGIN
Texture2D<float2> tNormalIn : register(t0);
RWTexture2D<float2> tOut0 : register(u0);
RWTexture2D<float2> tOut1 : register(u1);
RWTexture2D<float2> tOut2 : register(u2);
RWTexture2D<float2> tOut3 : register(u3);
// SM_BINDINGS_END

groupshared float3 groupNormals[1024];

float3 DecodeNormal(float2 encoded)
{
    float2 xy = encoded * 2.0 - 1.0;
    return normalize(float3(xy, 1.0 - abs(xy.x) - abs(xy.y)));
}

float2 EncodeNormal(float3 normal)
{
    normal /= abs(normal.x) + abs(normal.y) + abs(normal.z);
    return normal.xy * 0.5 + 0.5;
}

float3 AverageFour(float3 a, float3 b, float3 c, float3 d)
{
    float3 sum = a + b;
    sum += c;
    sum += d;
    return normalize(sum * 0.25);
}

float3 ReduceShared(uint2 localCoordinate, uint stride)
{
    uint row = localCoordinate.y * 32;
    uint x = localCoordinate.x;
    float3 topLeft = groupNormals[row + x];
    uint right = x + stride;
    float3 topRight = groupNormals[row + right];
    row += 32 * stride;
    float3 bottomLeft = groupNormals[row + x];
    float3 bottomRight = groupNormals[row + right];
    return AverageFour(topLeft, topRight, bottomLeft, bottomRight);
}

[numthreads(32, 32, 1)]
void mainCS(
    uint3 dispatchThreadId : SV_DispatchThreadID,
    uint3 groupThreadId : SV_GroupThreadID
)
{
    uint2 source = uint2(float2(dispatchThreadId.xy) * 2.0);
    float3 normal = AverageFour(
        DecodeNormal(tNormalIn.Load(uint3(source, 0))),
        DecodeNormal(tNormalIn.Load(uint3(source + uint2(1, 0), 0))),
        DecodeNormal(tNormalIn.Load(uint3(source + uint2(0, 1), 0))),
        DecodeNormal(tNormalIn.Load(uint3(source + uint2(1, 1), 0)))
    );
    tOut0[dispatchThreadId.xy] = EncodeNormal(normal);

    uint sharedIndex = groupThreadId.y * 32 + groupThreadId.x;
    groupNormals[sharedIndex] = normal;
    GroupMemoryBarrierWithGroupSync();

    if ((groupThreadId.x & 1) == 0 && (groupThreadId.y & 1) == 0)
    {
        normal = ReduceShared(groupThreadId.xy, 1);
        tOut1[dispatchThreadId.xy >> 1] = EncodeNormal(normal);
        groupNormals[sharedIndex] = normal;
    }
    GroupMemoryBarrierWithGroupSync();

    if ((groupThreadId.x & 3) == 0 && (groupThreadId.y & 3) == 0)
    {
        normal = ReduceShared(groupThreadId.xy, 2);
        tOut2[dispatchThreadId.xy >> 2] = EncodeNormal(normal);
        groupNormals[sharedIndex] = normal;
    }
    GroupMemoryBarrierWithGroupSync();

    if ((groupThreadId.x & 7) == 0 && (groupThreadId.y & 7) == 0)
    {
        normal = ReduceShared(groupThreadId.xy, 4);
        tOut3[dispatchThreadId.xy >> 3] = EncodeNormal(normal);
    }
}
