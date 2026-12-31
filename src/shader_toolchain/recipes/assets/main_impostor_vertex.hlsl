// The third basis component of row 0 is stored in LTW1.w. POS supplies
// the other two translation components. DATA holds the slot and paint.
struct ImpostorVertex
{
    uint2 instance : DATA;
    float2 row0 : LTW0;
    float4 row1 : LTW1;
    float4 row2 : LTW2;
    float2 translation : POS;
    float3 view : VIEW_DIR;
    uint corner : SV_VertexID;
};

struct RingView
{
    float tile;
    float neighbor;
    float delta;
};

RingView SelectRingView(uint ring, float azimuth)
{
    float location = azimuth / azimuthStep[ring];
    float2 span = rings[ring];
    float nearest = round(location);
    float column = fmod(nearest, span.y);
    RingView view;
    view.delta = location - nearest;
    view.tile = column + span.x;
    float next = column + (view.delta < 0.5 ? 1.0 : -1.0);
    view.neighbor = fmod(next, span.y) + span.x;
    return view;
}

// Rodrigues rotation about the object's up axis, then the billboard's
// horizontal axis. These are world-space rotations even on scaled instances.
float3x3 RotateAround(float3 axis, float angle)
{
    float s, c;
    sincos(angle, s, c);
    float3 scaled = (1.0 - c) * axis;
    float3 turn = axis * s;
    return float3x3(
        scaled.x * axis.x + c,      scaled.x * axis.y - turn.z, scaled.z * axis.x + turn.y,
        scaled.x * axis.y + turn.z, scaled.y * axis.y + c,      scaled.y * axis.z - turn.x,
        scaled.z * axis.x - turn.y, scaled.y * axis.z + turn.x, scaled.z * axis.z + c);
}

ImpostorVaryings mainVS(ImpostorVertex vertex)
{
    float4 corner = corners[vertex.corner];
    uint slot = vertex.instance.x;
    float3x4 placement = float3x4(
        float4(vertex.row0, vertex.row1.w, vertex.translation.x),
        float4(vertex.row1.xyz, vertex.translation.y), vertex.row2);
    float3x3 basis = (float3x3)placement;
    float radius = vecImpostorSlots[slot].fRadius;
    float3 center = mul(placement, float4(vecImpostorSlots[slot].vCenter, 1));

    // The centers of the first and last rings lie half a step from the poles.
    const float pi = 3.14159265;
    const float ringAngle = pi / 7.0;
    float azimuth = pi + atan2(vertex.view.x, vertex.view.z);
    // The atlas measures the polar angle from the negative Y axis.
    float down = vertex.view.y * -1.0;
    float polar = acos(down) - 0.5 * ringAngle;
    float nearest = round(polar / ringAngle);
    float tilt = polar / ringAngle - nearest;
    float latitude = min(nearest, 7.0);
    uint ring = uint(latitude);
    RingView view = SelectRingView(ring, azimuth);

    float3 horizontal = -frames[uint(view.tile)][0];
    float3 vertical = -frames[uint(view.tile)][1];
    float3 right = mul(basis, normalize(horizontal) * radius);
    float3 up = mul(basis, normalize(vertical) * radius);
    float3 offset = right * corner.x + up * corner.y;

    float yawAngle = (view.delta * azimuthStep[ring]) * saturate(polar / (0.5 * ringAngle));
    float3x3 yaw = RotateAround(normalize(basis._m01_m11_m21), yawAngle);
    float3 pitchAxis = mul(yaw, normalize(mul(basis, horizontal)));
    float3x3 pitch = RotateAround(normalize(pitchAxis), -(tilt * ringAngle));
    float3 world = center + mul(pitch, mul(yaw, offset));
    float3 cameraAxis = viewToWorld._m02_m12_m22;

    ImpostorVaryings output;
    output.layer = float(slot);
#if DEPTH
    world -= (cameraAxis * radius) * 0.025;
    output.position = mul(worldToViewProjection, float4(world, 1));
    output.uv = ImpostorAtlasUv(corner.zw, view.tile);
#else
    // Keep XY and W on the billboard. Only Z receives the per-slot depth push.
    float3 pushed = world + cameraAxis * (radius * vecImpostorSlots[slot].fPush);
    output.position = mul(worldToViewProjection, float4(world, 1));
    output.position.z = mul(worldToViewProjection, float4(pushed, 1)).z;
    output.uv = corner.zw;
    output.paint = vertex.instance.y;
    float2 ndc = output.position.xy / output.position.w;
    float2 screen = ndc * float2(0.5, -0.5) + 0.5;
    output.ditherUv = (screen * float2(cb_vuViewportSize)) / 128.0;
    float3 billboardUp = normalize(mul(pitch, mul(yaw, up)));
    float2 viewUp = mul((float3x3)worldToView, billboardUp).xy;
    output.rotation = -atan2(viewUp.x, viewUp.y);

    float adjacent = latitude + (tilt < 0.5 ? 1.0 : -1.0);
    RingView other = SelectRingView(uint(clamp(adjacent, 0.0, 7.0)), azimuth);
    output.tiles = float4(view.tile, view.neighbor, other.tile, other.neighbor);
    output.weights = float3(view.delta, tilt, other.delta) * 2.0;
#endif
    return output;
}
