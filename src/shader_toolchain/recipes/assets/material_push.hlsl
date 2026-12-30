#if VS_PUSH || VS_PUSH_PER_VERTEX
// Local contact map shared by placed assets and ground cover. The outer
// one percent of the map is inactive on all four sides.
struct PushContact
{
    float2 bend;
    float heightDelta;
    float influence;
};

float2 PushMapUv(float2 position)
{
    return (position - cb_vPushMapPos) * cb_vPushMapScale;
}

bool InsidePushMap(float2 uv)
{
    return all(uv >= 0.01) && all(uv <= 0.99);
}

PushContact ReadPushContact(Texture2D<float3> map, float2 uv, float z)
{
    uint2 cell = uint2(uv * cb_uPushMapSize);
    float3 push = map.Load(int3(cell, 0));
    float height = push.z * cb_fPushMapDepth + cb_fPushMapZ;

    PushContact contact;
    contact.heightDelta = z - (1.0 + height);
    contact.influence = 1.0 - min(1.0, abs(contact.heightDelta));
    contact.bend = push.xy * 2.0 - 1.0;
    return contact;
}
#endif
