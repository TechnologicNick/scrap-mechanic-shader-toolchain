// One ring around the center in row-major order. Both filters accumulate in this order.
static const float2 NEIGHBOR_OFFSETS[8] = {
    float2(-1, -1), float2(0, -1), float2(1, -1),
    float2(-1,  0),                float2(1,  0),
    float2(-1,  1), float2(0,  1), float2(1,  1)
};
