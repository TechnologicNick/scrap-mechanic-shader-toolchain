"""Run semantic shaders against exact DXBC on a D3D11 device."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .game_samplers import verify_samplers
from .hlsl import load_semantic_records
from .material_fixture import material_vertex, pixel_output_layout
from .reconstruct import ToolchainError, repository_root, verify_output
from .reflect import ShaderReflector, check_stage_linkage
from .sbc import D3DCompiler


FULLSCREEN_UV_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float2 uv : UV0;
    float2 unscaledUv : UNSCALED_UV0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.0, 1.0);
    output.uv = coordinates[vertexId];
    output.unscaledUv = output.uv;
    return output;
}
"""

FULLSCREEN_UNSCALED_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float2 unscaledUv : UNSCALED_UV0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] = {
        float2(-1.0, -1.0), float2(3.0, -1.0), float2(-1.0, 3.0)
    };
    static const float2 coordinates[3] = {
        float2(0.0, 1.0), float2(2.0, 1.0), float2(0.0, -1.0)
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.0, 1.0);
    output.unscaledUv = coordinates[vertexId];
    return output;
}
"""

FULLSCREEN_VOXEL_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float4 texcoord0 : TEXCOORD0;
    float4 texcoord1 : TEXCOORD1;
    float4 texcoord2 : TEXCOORD2;
    float4 texcoord3 : TEXCOORD3;
    float4 texcoord4 : TEXCOORD4;
    float4 edge : EDGE0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] = {
        float2(-1.0, -1.0), float2(3.0, -1.0), float2(-1.0, 3.0)
    };
    static const float2 coordinates[3] = {
        float2(0.0, 1.0), float2(2.0, 1.0), float2(0.0, -1.0)
    };
    HarnessVertexOutput output;
    float2 uv = coordinates[vertexId];
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.texcoord0 = float4(uv, 0.5, 0.25);
    output.texcoord1 = float4(0.0, 0.0, 1.0, 0.5);
    output.texcoord2 = float4(1.0, 0.0, 0.0, 0.25);
    output.texcoord3 = float4(0.35, 0.25, 0.20, 0.20);
    output.texcoord4 = float4(uv * 0.25, 0.375, 0.625);
    output.edge = float4(0.25, 0.5, 0.75, 1.0);
    return output;
}
"""

DECALS_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    noperspective centroid float2 screenUv : TEXCOORD0;
    nointerpolation uint decalIndex : INDEX0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] = {
        float2(-1.0, -1.0), float2(3.0, -1.0), float2(-1.0, 3.0)
    };
    static const float2 coordinates[3] = {
        float2(0.0, 1.0), float2(2.0, 1.0), float2(0.0, -1.0)
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.0, 1.0);
    output.screenUv = coordinates[vertexId];
    output.decalIndex = 0;
    return output;
}
"""

FULLSCREEN_GUI_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
#if GUI_UV_FIRST
    float2 uv : TEXCOORD0;
    float4 color : TEXCOORD1;
#else
    float4 color : TEXCOORD0;
    float2 uv : TEXCOORD1;
#endif
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.0, 1.0);
    output.uv = coordinates[vertexId];
    output.color = float4(coordinates[vertexId], 0.625, 0.875);
    return output;
}
"""

FULLSCREEN_DEBUG_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float4 viewPosition : VIEW_POSITION0;
    float3 screenUv : SCREEN_UV0;
    nointerpolation float4 color : TEXCOORD0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.0, 1.0);
    output.viewPosition = float4(positions[vertexId], -12.0, 1.0);
    output.screenUv = float3(coordinates[vertexId], 0.5);
    output.color = float4(0.25, 0.5, 0.75, 0.625);
    return output;
}
"""

FULLSCREEN_LINE_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float2 uv : TEXCOORD0;
    float endFade : TEXCOORD1;
    nointerpolation float fadeScale : TEXCOORD2;
    nointerpolation float3 color : COLOR0;
    noperspective centroid float3 screenUv : SCREEN_UV0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.uv = coordinates[vertexId];
    output.endFade = coordinates[vertexId].x;
    output.fadeScale = 0.625;
    output.color = float3(0.25, 0.5, 0.75);
    output.screenUv = float3(coordinates[vertexId], 0.5);
    return output;
}
"""

FULLSCREEN_IMPOSTOR_VERTEX = """
struct VertexOutput
{
    float4 position : SV_Position0;
    float4 atlasUv : TEXCOORD0;
    nointerpolation float atlasLayer : TEXCOORD1;
    linear noperspective centroid float4 screenUv : TEXCOORD2;
    nointerpolation float facingSlice : TEXCOORD3;
    nointerpolation float4 blendSlices : TEXCOORD4;
    nointerpolation float3 blendWeights : TEXCOORD5;
    nointerpolation uint packedData : TEXCOORD6;
};

VertexOutput harnessVS(uint vertexId : SV_VertexID)
{
    float2 positions[3] = {
        float2(-1.0, -1.0), float2(-1.0, 3.0), float2(3.0, -1.0)
    };
    VertexOutput output;
    float2 p = positions[vertexId];
    output.position = float4(p, 0.5, 1.0);
    output.atlasUv = float4(p * float2(0.5, -0.5) + 0.5, 0.0, 0.0);
    output.atlasLayer = (float)(vertexId & 3u);
    output.screenUv = float4(output.atlasUv.xy, 0.0, 1.0);
    output.facingSlice = 0.0;
    output.blendSlices = float4(0.0, 1.0, 2.0, 3.0);
    output.blendWeights = float3(0.25, 0.5, 0.75);
    output.packedData = 0x7f804020u + vertexId;
    return output;
}
"""

FULLSCREEN_CLUTTER_IMPOSTOR_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float depthFade : TEXCOORD0;
    float3 viewNormal : TEXCOORD1;
    float4 texcoord : TEXCOORD2;
    nointerpolation float4 tint : TEXCOORD3;
    nointerpolation uint4 slice : TEXCOORD4;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.0, 1.0);
    output.depthFade = 0.625;
    output.viewNormal = normalize(float3(0.35, 0.8, 0.48));
    output.texcoord = float4(coordinates[vertexId], 0.0, 0.0);
    output.tint = float4(0.25, 0.5, 0.75, asfloat(0u));
    output.slice.w = 0;
    return output;
}
"""

FULLSCREEN_TEXT_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float3 viewPosition : VIEW_POSITION0;
    float2 uv : UV0;
    float3 normal : NORMAL0;
    float4 color : VERTEXCOLOR0;
    nointerpolation float3 instanceAsg : INSTANCE_ASG0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.viewPosition = float3(positions[vertexId], -10.0);
    output.uv = coordinates[vertexId];
    output.normal = normalize(float3(0.35, 0.8, 0.48));
    output.color = float4(0.25, 0.5, 0.75, 0.625);
    output.instanceAsg = float3(0.07, 0.28, 0.875);
    return output;
}
"""

FULLSCREEN_BILLBOARD_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float3 texcoord : TEXCOORD0;
    float alphaScale : TEXCOORD1;
    nointerpolation uint packedColor : COLOR0;
    float depthOffset : TEXCOORD2;
    float minimumSize : TEXCOORD3;
    float3 viewPosition : VIEW_POSITION0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.texcoord = float3(coordinates[vertexId], 0.0);
    output.alphaScale = 0.375;
    output.packedColor = 0xffc08040u;
    output.depthOffset = 0.125;
    output.minimumSize = 0.5;
    output.viewPosition = float3(positions[vertexId], -10.0);
    return output;
}
"""

FULLSCREEN_EDITOR_TERRAIN_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float2 materialUv : TEXCOORD1;
    float2 worldUv : TEXCOORD3;
    float4 color : TEXCOORD2;
    float4 tangent : TEXCOORD4;
    float4 bitangent : TEXCOORD5;
    float3 normal : TEXCOORD6;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.materialUv = coordinates[vertexId];
    output.worldUv = coordinates[vertexId] * 0.25;
    output.color = float4(0.25, 0.5, 0.75, 1.0);
    output.tangent = float4(1.0, 0.0, 0.0, 0.0);
    output.bitangent = float4(0.0, 1.0, 0.0, 0.0);
    output.normal = float3(0.0, 0.0, 1.0);
    return output;
}
"""

FULLSCREEN_TERRAIN_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float2 uv : UV0;
    float2 worldUv : WORLD_UV0;
    float3 color : COLOR0;
    nointerpolation uint tileIndex : TILE_INDEX0;
    float4 tangent : TEXCOORD5;
    float4 bitangent : TEXCOORD6;
    float3 normal : TEXCOORD7;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.uv = coordinates[vertexId];
    output.worldUv = coordinates[vertexId] * 0.25;
    output.color = float3(0.25, 0.5, 0.75);
    output.tileIndex = 0;
    output.tangent = float4(1.0, 0.0, 0.0, 0.0);
    output.bitangent = float4(0.0, 1.0, 0.0, 0.0);
    output.normal = float3(0.0, 0.0, 1.0);
    return output;
}
"""

FULLSCREEN_SLANT_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float3 viewPosition : VIEW_POSITION0;
    float2 uv : UV0;
    float3 normal : NORMAL0;
    float3 tangent : TANGENT0;
    float3 bitangent : BITANGENT0;
    float4 color : VERTEXCOLOR0;
    noperspective float3 screenUv : SCREEN_UV0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.viewPosition = float3(positions[vertexId], -10.0);
    output.uv = coordinates[vertexId];
    output.normal = float3(0.0, 0.0, 1.0);
    output.tangent = float3(1.0, 0.0, 0.0);
    output.bitangent = float3(0.0, 1.0, 0.0);
    output.color = float4(0.25, 0.5, 0.75, 0.625);
    output.screenUv = float3(coordinates[vertexId], 0.5);
    return output;
}
"""

FULLSCREEN_CLUTTER_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float2 uv : UV0;
    nointerpolation float3 color : COLOR0;
    float3 normal : NORMAL0;
    float3 tangent : TANGENT0;
    float3 bitangent : BITANGENT0;
    float3 viewPosition : VIEW_POSITION0;
    float occlusion : OCCLUSION0;
    float filterValue : FILTER0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.uv = coordinates[vertexId];
    output.color = float3(0.25, 0.5, 0.75);
    output.normal = float3(0.0, 0.0, 1.0);
    output.tangent = float3(1.0, 0.0, 0.0);
    output.bitangent = float3(0.0, 1.0, 0.0);
    output.viewPosition = float3(positions[vertexId], -10.0);
    output.occlusion = 0.625;
    output.filterValue = 0.5;
    return output;
}
"""

FULLSCREEN_BLOCK_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float3 viewPosition : VIEW_POSITION0;
    float2 uv : UV0;
    float3 normal : NORMAL0;
    float3 tangent : TANGENT0;
    float3 bitangent : BITANGENT0;
    float4 color : VERTEXCOLOR0;
    noperspective float3 screenUv : SCREEN_UV0;
    float4 fogColor : FOG_COLOR0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.viewPosition = float3(positions[vertexId], -10.0);
    output.uv = coordinates[vertexId];
    output.normal = float3(0.0, 0.0, 1.0);
    output.tangent = float3(1.0, 0.0, 0.0);
    output.bitangent = float3(0.0, 1.0, 0.0);
    output.color = float4(0.25, 0.5, 0.75, 0.625);
    output.screenUv = float3(coordinates[vertexId], 0.5);
    output.fogColor = float4(0.05, 0.1, 0.15, 0.25);
    return output;
}
"""

FULLSCREEN_CHARACTER_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float3 viewPosition : VIEW_POSITION0;
    float4 uv0 : UV0;
    float4 uv1 : UV1;
    float3 normal : NORMAL0;
    float3 tangent : TANGENT0;
    float3 bitangent : BITANGENT0;
    float3 objectTangent : OBJECT_TANGENT0;
    float4 color : VERTEXCOLOR0;
    noperspective float3 screenUv : SCREEN_UV0;
    float4 fogColor : FOG_COLOR0;
    float4 occlusion : OCCLUSION0;
    float4 planeViewPosition : PLANE_VIEW_POS0;
    float3 laserOffset : LASER_OFFSET0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.viewPosition = float3(positions[vertexId], -10.0);
    output.uv0 = float4(coordinates[vertexId], 0.25, 0.75);
    output.uv1 = float4(coordinates[vertexId] * 0.5, 0.375, 0.625);
    output.normal = float3(0.0, 0.0, 1.0);
    output.tangent = float3(1.0, 0.0, 0.0);
    output.bitangent = float3(0.0, 1.0, 0.0);
    output.objectTangent = float3(1.0, 0.0, 0.0);
    output.color = float4(0.25, 0.5, 0.75, 0.625);
    output.screenUv = float3(coordinates[vertexId], 0.5);
    output.fogColor = float4(0.05, 0.1, 0.15, 0.25);
    output.occlusion = float4(0.25, 0.5, 0.625, 0.75);
    output.planeViewPosition = float4(positions[vertexId], -10.0, 1.0);
    output.laserOffset = float3(0.0, 0.0, 0.125);
    return output;
}
"""

FULLSCREEN_PARTICLE_VERTEX = """
struct HarnessVertexOutput
{
    float4 position : SV_Position0;
    float4 color : COLOR0;
    float3 light : LIGHT0;
    float3 lightDirection : LIGHT_DIR0;
    float4 tangent : TANGENT0;
    float2 texcoord : TEXCOORD1;
    float2 viewPosition : TEXCOORD2;
    float2 edgeData : TEXCOORD4;
    float3 linearDepth : LINEAR_DEPTH0;
    nointerpolation uint techniqueIndex : PS_TECH_INDEX0;
};

HarnessVertexOutput harnessVS(uint vertexId : SV_VertexID0)
{
    static const float2 positions[3] =
    {
        float2(-1.0, -1.0),
        float2( 3.0, -1.0),
        float2(-1.0,  3.0),
    };
    static const float2 coordinates[3] =
    {
        float2(0.0,  1.0),
        float2(2.0,  1.0),
        float2(0.0, -1.0),
    };
    HarnessVertexOutput output;
    output.position = float4(positions[vertexId], 0.5, 1.0);
    output.color = float4(0.25, 0.5, 0.75, 0.625);
    output.light = float3(0.4, 0.5, 0.6);
    output.lightDirection = normalize(float3(0.25, 0.5, 0.75));
    output.tangent = float4(0.0, 1.0, 0.0, 1.0);
    output.texcoord = coordinates[vertexId];
    output.viewPosition = positions[vertexId];
    output.edgeData = float2(0.375, 0.625);
    output.linearDepth = float3(0.0, 0.0, 10.0);
    output.techniqueIndex = 0;
    return output;
}
"""

VERTEX_HARNESSES = {
    "fullscreen_uv": FULLSCREEN_UV_VERTEX,
    "fullscreen_unscaled": FULLSCREEN_UNSCALED_VERTEX,
    "fullscreen_packed_uv": FULLSCREEN_UV_VERTEX,
    "fullscreen_voxel": FULLSCREEN_VOXEL_VERTEX,
    "decals": DECALS_VERTEX,
    "fullscreen_gui": FULLSCREEN_GUI_VERTEX,
    "fullscreen_debug": FULLSCREEN_DEBUG_VERTEX,
    "fullscreen_line": FULLSCREEN_LINE_VERTEX,
    "fullscreen_impostor": FULLSCREEN_IMPOSTOR_VERTEX,
    "fullscreen_clutter_impostor": FULLSCREEN_CLUTTER_IMPOSTOR_VERTEX,
    "fullscreen_text": FULLSCREEN_TEXT_VERTEX,
    "fullscreen_billboard": FULLSCREEN_BILLBOARD_VERTEX,
    "fullscreen_terrain": FULLSCREEN_TERRAIN_VERTEX,
    "fullscreen_editor_terrain": FULLSCREEN_EDITOR_TERRAIN_VERTEX,
    "fullscreen_slant": FULLSCREEN_SLANT_VERTEX,
    "fullscreen_clutter": FULLSCREEN_CLUTTER_VERTEX,
    "fullscreen_block": FULLSCREEN_BLOCK_VERTEX,
    "fullscreen_character": FULLSCREEN_CHARACTER_VERTEX,
    "fullscreen_particle": FULLSCREEN_PARTICLE_VERTEX,
}


def fullscreen_uv_vertex(compiler: D3DCompiler, pixel: bytes) -> bytes:
    """Match both TexCoord packing conventions found in the fullscreen passes."""
    inputs = ShaderReflector().abi(pixel, include_bindings=True)["inputs"]
    # With UV omitted, UNSCALED_UV occupies xy. Otherwise both float2 values
    # occupy v1, even when the pixel shader only consumes the second pair.
    unscaled_only = any(
        row["semantic"] == "UNSCALED_UV" and row["mask"] == 3 for row in inputs
    )
    source = FULLSCREEN_UNSCALED_VERTEX if unscaled_only else FULLSCREEN_UV_VERTEX
    return compiler.compile(source, "harnessVS", "vs_5_0")


def fullscreen_gui_vertex(compiler: D3DCompiler, pixel: bytes) -> bytes:
    """Silhouettes put UV before tint, other GUI passes put tint first."""
    inputs = ShaderReflector().abi(pixel, include_bindings=True)["inputs"]
    uv_first = any(
        row["semantic"] == "TEXCOORD" and row["index"] == 0 and row["mask"] == 3
        for row in inputs
    )
    source = f"#define GUI_UV_FIRST {int(uv_first)}\n" + FULLSCREEN_GUI_VERTEX
    return compiler.compile(source, "harnessVS", "vs_5_0")


def select_shader_pair(
    manifest: dict[str, Any], source_name: str, pixel_selector: str | None = None
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Select the single semantic pixel shader and matching exact vertex shader."""
    shaders = [
        shader
        for shader in manifest["shaders"]
        if shader["source_name"] == source_name
    ]
    pixels = [
        shader
        for shader in shaders
        if shader["stage"] == "pixel" and shader.get("semantic_hlsl_path")
    ]
    if pixel_selector is not None:
        pixels = [shader for shader in pixels if shader["selector"] == pixel_selector]
    vertices = [shader for shader in shaders if shader["stage"] == "vertex"]
    if len(pixels) != 1:
        raise ToolchainError(
            f"{source_name} needs exactly one semantic pixel variant; "
            f"found {len(pixels)}"
        )
    execution = pixels[0].get("semantic_execution", {}) if len(pixels) == 1 else {}
    if execution.get("vertex_harness") in VERTEX_HARNESSES or (
        execution.get("vertex_harness") == "mesh_material"
    ):
        return None, pixels[0]
    vertex_selector = execution.get("vertex_selector")
    if vertex_selector:
        vertices = [
            shader
            for shader in manifest["shaders"]
            if shader["selector"] == vertex_selector and shader["stage"] == "vertex"
        ]
    if len(vertices) != 1:
        raise ToolchainError(
            f"{source_name} needs exactly one vertex variant; found {len(vertices)}"
        )
    return vertices[0], pixels[0]


def select_compute_shader(
    manifest: dict[str, Any], source_name: str, selector: str | None = None
) -> dict[str, Any]:
    shaders = [
        shader
        for shader in manifest["shaders"]
        if shader["source_name"] == source_name
        and shader["stage"] == "compute"
        and shader.get("semantic_hlsl_path")
    ]
    if selector is not None:
        shaders = [shader for shader in shaders if shader["selector"] == selector]
    if len(shaders) != 1:
        raise ToolchainError(
            f"{source_name} needs exactly one semantic compute variant; "
            f"found {len(shaders)}"
        )
    return shaders[0]


def select_fuzz_shader(
    manifest: dict[str, Any], source_name: str, selector: str | None
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Keep pixel selection as the default. Mesh capture requires a VS selector."""
    for shader in manifest["shaders"]:
        if shader["source_name"] != source_name or not shader.get("semantic_hlsl_path"):
            continue
        if shader["stage"] == "compute":
            return None, select_compute_shader(manifest, source_name, selector)
        if shader["stage"] == "vertex" and shader["selector"] == selector:
            if shader.get("semantic_execution", {}).get("kind") != "mesh_vertex":
                raise ToolchainError(f"{selector} has no vertex execution fixture")
            return None, shader
    return select_shader_pair(manifest, source_name, selector)


def _semantic_source(
    corpus: Path,
    manifest: dict[str, Any],
    shader: dict[str, Any],
) -> str:
    relative = shader["semantic_hlsl_path"]
    module_path = corpus / relative
    semantic_root = corpus / "semantic"
    records = (s for s in manifest["shaders"] if s.get("semantic_hlsl_path") == relative)
    try:
        variants = load_semantic_records(
            module_path, semantic_root, records, selector=shader["selector"]
        )
        return variants[shader["selector"]]
    except KeyError as error:
        raise ToolchainError(
            f"semantic module does not contain {shader['selector']}"
        ) from error


def compile_semantic_shader(
    corpus: Path,
    manifest: dict[str, Any],
    shader: dict[str, Any],
    compiler: D3DCompiler,
) -> tuple[bytes, str]:
    source = _semantic_source(corpus, manifest, shader)
    return compiler.compile_variant(source, shader), source


@dataclass(frozen=True)
class TextureInput:
    slot: int
    kind: str
    mips: int
    slices: int
    size: tuple[int, int]

    def argument(self, width: int, height: int) -> str:
        value = f"{self.slot}:{self.kind}:{self.mips}:{self.slices}"
        if self.size != (width, height):
            value += f":{self.size[0]}x{self.size[1]}"
        return value


def texture_inputs(execution: dict[str, Any], width: int, height: int) -> list[TextureInput]:
    """Resolve the manifest's parallel lists to one validated layout per input slot."""
    default_slices = {"2d": 1, "3d": 4, "2darray": 6, "cube": 6, "cubearray": 12}
    slots = execution.get("texture_slots", [execution.get("texture_slot", 0)])
    count = len(slots)
    kinds = execution.get("texture_kinds", ["2d"] * count)
    mips = execution.get("texture_mips", [1] * count)
    slices = execution.get("texture_slices", [default_slices.get(k) for k in kinds])
    sizes = execution.get("texture_sizes", [(width, height)] * count)
    if any(len(values) != count for values in (kinds, mips, slices, sizes)):
        raise ToolchainError("texture slots, kinds, mips, slices and sizes must have equal lengths")

    inputs = []
    for slot, kind, levels, layers, size in zip(slots, kinds, mips, slices, sizes, strict=True):
        if kind not in default_slices:
            raise ToolchainError("unsupported texture kind")
        if (
            not isinstance(size, (list, tuple)) or len(size) != 2
            or any(type(n) is not int or not 1 <= n <= 4096 for n in size)
            or kind.startswith("cube") and size[0] != size[1]
        ):
            raise ToolchainError(f"invalid texture dimensions at t{slot}")
        layers, levels = int(layers), int(levels)
        if (
            not 1 <= layers <= 2048 or kind == "2d" and layers != 1
            or kind == "cube" and layers != 6 or kind == "cubearray" and layers % 6
        ):
            raise ToolchainError(f"invalid texture slice count at t{slot}")
        largest = max(size[0], size[1], layers if kind == "3d" else 1)
        if not 1 <= levels <= largest.bit_length():
            raise ToolchainError(f"invalid texture mip count at t{slot}")
        inputs.append(TextureInput(int(slot), kind, levels, layers, (size[0], size[1])))
    return inputs


def structured_buffers_argument(bindings: list[dict[str, Any]]) -> str:
    """Preserve the initialization profile for both read-only and writable buffers."""
    return ",".join(
        f"{b['slot']}:{b['elements']}:{b['stride']}:{b['profile']}" for b in bindings
    )


def invoke_harness(
    harness: Path,
    vertex: Path | None,
    baseline: Path,
    candidate: Path,
    *,
    cases: int,
    seed: int,
    width: int,
    height: int,
    dispatch_width: int,
    dispatch_height: int,
    absolute_tolerance: float,
    relative_tolerance: float,
    ulp_tolerance: int,
    textures: list[TextureInput],
    smooth_texture_slots: list[int],
    monochrome_texture_slots: list[int],
    structured_inputs: list[dict[str, Any]],
    structured_output_elements: int,
    structured_output_stride: int,
    structured_outputs: list[dict[str, Any]],
    samplers: list[dict[str, Any]],
    constant_buffers: list[dict[str, Any]],
    output_kind: str,
    output_components: int,
    output_targets: int,
    output_target_components: list[int],
    texture_outputs: bool,
    shader_stage: str,
    thread_group: list[int],
    failure_dir: Path | None,
    warp: bool,
    driver_defaults: bool,
    bitwise: bool,
    fixture: str,
    capture_dir: Path | None = None,
    glass_alpha_word: int | None = None,
    glass_buffer_slot: int = 0,
    game_samplers: str | None = None,
) -> dict[str, Any]:
    command = [
        str(harness),
        "--stage",
        shader_stage,
        "--fixture",
        fixture,
        "--baseline",
        str(baseline),
        "--candidate",
        str(candidate),
        "--cases",
        str(cases),
        "--seed",
        str(seed),
        "--width",
        str(width),
        "--height",
        str(height),
        "--dispatch-width",
        str(dispatch_width),
        "--dispatch-height",
        str(dispatch_height),
        "--absolute-tolerance",
        str(absolute_tolerance),
        "--relative-tolerance",
        str(relative_tolerance),
        "--ulp-tolerance",
        str(ulp_tolerance),
        "--textures",
        ",".join(t.argument(width, height) for t in textures),
        "--structured-inputs",
        structured_buffers_argument(structured_inputs),
        "--smooth-texture-slots",
        ",".join(str(slot) for slot in smooth_texture_slots),
        "--monochrome-texture-slots",
        ",".join(str(slot) for slot in monochrome_texture_slots),
        "--structured-output-elements",
        str(structured_output_elements),
        "--structured-output-stride",
        str(structured_output_stride),
        "--structured-outputs",
        structured_buffers_argument(structured_outputs),
        "--samplers",
        ",".join(
            f"{sampler['slot']}:{sampler['filter']}"
            + (":comparison" if sampler.get("comparison", False) else "")
            for sampler in samplers
        ),
        "--constant-buffers",
        ",".join(
            f"{binding['slot']}:{binding['profile']}"
            for binding in constant_buffers
        ),
        "--output",
        output_kind,
        "--output-components",
        str(output_components),
        "--output-targets",
        str(output_targets),
        "--output-target-components",
        ",".join(str(value) for value in output_target_components),
        "--texture-outputs",
        "1" if texture_outputs else "0",
        "--thread-group",
        ",".join(str(value) for value in thread_group),
    ]
    if vertex is not None:
        command.extend(("--vertex", str(vertex)))
    if failure_dir is not None:
        command.extend(("--failure-dir", str(failure_dir)))
    if capture_dir is not None:
        command.extend(("--capture-dir", str(capture_dir)))
    if glass_alpha_word is not None:
        command.extend(("--glass-alpha-word", hex(glass_alpha_word)))
    if glass_buffer_slot:
        command.extend(("--glass-buffer-slot", str(glass_buffer_slot)))
    if warp:
        command.append("--warp")
    if driver_defaults:
        command.append("--driver-defaults")
    if bitwise:
        command.append("--bitwise")
    if game_samplers is not None:
        command.extend(("--game-samplers", game_samplers))
    result = run_harness(command)
    verify_samplers(result, game_samplers)
    return result


def run_harness(command: list[str]) -> dict[str, Any]:
    """Run the D3D11 comparison and verify its verdict and strict word count."""
    process = subprocess.run(command, capture_output=True, text=True, check=False)
    if process.returncode not in (0, 2):
        diagnostic = process.stderr.strip() or process.stdout.strip()
        raise ToolchainError(f"GPU differential runner failed: {diagnostic}")
    try:
        report = json.loads(process.stdout)
    except json.JSONDecodeError as error:
        raise ToolchainError("GPU differential runner returned invalid JSON") from error
    if bool(report.get("passed")) != (process.returncode == 0):
        raise ToolchainError("GPU differential runner result disagrees with exit code")
    if "--bitwise" in command and (
        report.get("bitwise") is not True or not report.get("compared_values")
        or report["passed"] != (report.get("exact_values") == report["compared_values"])
    ):
        raise ToolchainError("GPU differential runner did not enforce bitwise comparison")
    return report


def fuzz_semantic_shader(
    corpus: Path,
    *,
    source_name: str = "post_fxaa",
    pixel_selector: str | None = None,
    cases: int = 256,
    seed: int = 0x534D465841413031,
    width: int = 64,
    height: int = 64,
    absolute_tolerance: float = 0.0,
    relative_tolerance: float = 0.0,
    ulp_tolerance: int = 0,
    failure_dir: Path | None = None,
    harness: Path | None = None,
    warp: bool = False,
    driver_defaults: bool = False,
    bitwise: bool = False,
    game_samplers: str | None = None,
    verify_corpus: bool = True,
    prove: bool = False,
    restore_order: bool = False,
    source_replacements: dict[str, str] | None = None,
    manifest: dict[str, Any] | None = None,
    expanded_sources: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compile a semantic shader and compare its output with the recovered DXBC."""
    if warp and driver_defaults:
        raise ToolchainError("--driver-defaults only applies to hardware")
    if cases < 1 or width < 1 or height < 1:
        raise ToolchainError("cases, width, and height must be positive")
    if absolute_tolerance < 0 or relative_tolerance < 0:
        raise ToolchainError("comparison tolerances must be non-negative")
    if ulp_tolerance < 0:
        raise ToolchainError("ULP tolerance must be non-negative")
    if bitwise and (absolute_tolerance or relative_tolerance or ulp_tolerance):
        raise ToolchainError("--bitwise requires zero numeric tolerances")
    if verify_corpus:
        verify_output(corpus, verify_hlsl_fingerprints=False)
    if manifest is None:
        manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    vertex, shader = select_fuzz_shader(manifest, source_name, pixel_selector)
    baseline_path = corpus / shader["dxbc_path"]
    compiler = D3DCompiler()
    source = (
        _semantic_source(corpus, manifest, shader) if expanded_sources is None
        else expanded_sources[shader["selector"]]
    )
    applied_replacements: list[str] = []
    if source_replacements:
        for marker, replacement in source_replacements.items():
            occurrences = source.count(marker)
            if occurrences != 1:
                raise ToolchainError(
                    f"source probe marker must occur exactly once: {marker!r} "
                    f"(found {occurrences})"
                )
            source = source.replace(marker, replacement)
            applied_replacements.append(marker)
    candidate = compiler.compile_variant(source, shader)
    order_validation = None
    if restore_order:
        from .proof.order import validated_output

        candidate, order_validation = validated_output(
            shader["selector"], baseline_path.read_bytes(), candidate,
        )
    report = compare_shader(
        corpus, vertex, shader, candidate, cases=cases, seed=seed, harness=harness,
        warp=warp, driver_defaults=driver_defaults, bitwise=bitwise, game_samplers=game_samplers,
        width=width, height=height, absolute_tolerance=absolute_tolerance,
        relative_tolerance=relative_tolerance, ulp_tolerance=ulp_tolerance, failure_dir=failure_dir,
    )
    report["source_probe_markers"] = applied_replacements
    comparison = report["comparison"]
    if order_validation:
        report.update(order_validation)
        if (
            report["validation"]["original_sha256"] != report["baseline_dxbc_sha256"]
            or report["validation"]["rebuilt_sha256"] != report["candidate_dxbc_sha256"]
        ):
            raise ToolchainError("ordered shader hashes changed during the comparison")
    elif prove:
        from .proof.solver import verify_bytecodes

        # Use the very same compiled candidate that was given to D3D11,
        # including any edits made in memory by the coverage probes.
        proof = verify_bytecodes(baseline_path.read_bytes(), candidate).record
        if proof["original_sha256"] != report["baseline_dxbc_sha256"]:
            raise ToolchainError("the baseline changed during the comparison")
        report["validation"] = proof
    if failure_dir is not None and not comparison["passed"]:
        failure_dir.mkdir(parents=True, exist_ok=True)
        (failure_dir / "candidate.hlsl").write_text(
            source, encoding="utf-8", newline="\n"
        )
        (failure_dir / "run.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return report


def compare_shader(
    corpus: Path, vertex: dict[str, Any] | None, shader: dict[str, Any], candidate: bytes, *,
    cases: int, seed: int, harness: Path | None, warp: bool, bitwise: bool,
    game_samplers: str | None, driver_defaults: bool = False,
    width: int = 64, height: int = 64, absolute_tolerance: float = 0.0,
    relative_tolerance: float = 0.0, ulp_tolerance: int = 0, failure_dir: Path | None = None,
) -> dict[str, Any]:
    """Draw a particular DXBC pair. Compilation and proof policy belong to the caller."""
    source_name = shader["source_name"]
    shader_stage = shader["stage"]
    execution = shader.get("semantic_execution", {})
    baseline = (corpus / shader["dxbc_path"]).read_bytes()
    baseline_hash = hashlib.sha256(baseline).hexdigest()
    if shader.get("dxbc_sha256", baseline_hash) != baseline_hash:
        raise ToolchainError(f"{shader['selector']}: original DXBC changed before execution")
    if shader_stage == "pixel":
        # Older manifests assumed RGBA targets, including unbound slots.
        outputs = ShaderReflector().abi(baseline)["outputs"]
        execution = {**execution, **pixel_output_layout(outputs)}
    fixture = str(execution.get("fixture", ""))
    if not bitwise:
        absolute_tolerance = float(execution.get("absolute_tolerance", absolute_tolerance))
        relative_tolerance = float(execution.get("relative_tolerance", relative_tolerance))
        ulp_tolerance = int(execution.get("ulp_tolerance", ulp_tolerance))
    width = int(execution.get("width", width))
    height = int(execution.get("height", height))
    dispatch_width = int(execution.get("dispatch_width", width))
    dispatch_height = int(execution.get("dispatch_height", height))
    if dispatch_width < 1 or dispatch_height < 1:
        raise ToolchainError("dispatch dimensions must be positive")
    textures = texture_inputs(execution, width, height)
    smooth_texture_slots = [
        int(slot) for slot in execution.get("smooth_texture_slots", [])
    ]
    monochrome_texture_slots = [
        int(slot) for slot in execution.get("monochrome_texture_slots", [])
    ]
    structured_inputs = [
        {
            "slot": int(binding["slot"]),
            "elements": int(binding["elements"]),
            "stride": int(binding.get("stride", 4)),
            "profile": str(binding.get("profile", "random")),
        }
        for binding in execution.get("structured_inputs", [])
    ]
    structured_output_elements = int(
        execution.get("structured_output_elements", 0)
    )
    structured_output_stride = int(execution.get("structured_output_stride", 4))
    structured_outputs = [
        {
            "slot": int(binding["slot"]),
            "elements": int(binding["elements"]),
            "stride": int(binding.get("stride", 4)),
            "profile": str(binding.get("profile", "zero")),
        }
        for binding in execution.get("structured_outputs", [])
    ]
    if structured_output_elements and not structured_outputs:
        structured_outputs = [{
            "slot": 0,
            "elements": structured_output_elements,
            "stride": structured_output_stride,
            "profile": "zero",
        }]
    if any(
        binding["slot"] < 0 or binding["elements"] < 1
        or binding["stride"] < 4 or binding["stride"] % 4
        or binding["profile"] not in (
            "random", "zero", "volumetric", "main-light"
        )
        for binding in structured_inputs
    ) or any(
        binding["slot"] < 0 or binding["elements"] < 1
        or binding["stride"] < 4 or binding["stride"] % 4
        or binding["profile"] not in ("zero", "hdr-feedback", "hdr-setting")
        for binding in structured_outputs
    ) or structured_output_elements < 0 or structured_output_stride < 4 \
            or structured_output_stride % 4:
        raise ToolchainError("invalid structured-buffer binding")
    samplers = execution.get(
        "samplers",
        [
            {
                "slot": int(execution.get("sampler_slot", 6)),
                "filter": str(execution.get("filter", "linear")),
            }
        ],
    )
    samplers = [
        {
            "slot": int(sampler["slot"]),
            "filter": str(sampler["filter"]),
            "comparison": bool(sampler.get("comparison", False)),
        }
        for sampler in samplers
    ]
    constant_buffers = execution.get(
        "constant_buffers",
        [
            {
                "slot": int(execution.get("constant_buffer_slot", 5)),
                "profile": str(
                    execution.get("constant_profile", "projection")
                ),
            }
        ],
    )
    constant_buffers = [
        {"slot": int(binding["slot"]), "profile": str(binding["profile"])}
        for binding in constant_buffers
    ]
    output_kind = str(execution.get("output", "color"))
    output_components = int(
        execution.get("output_components", 1 if output_kind == "depth" else 4)
    )
    output_targets = int(execution.get("output_targets", 1))
    texture_outputs = bool(execution.get("texture_outputs", not structured_outputs))
    output_target_components = [
        int(value)
        for value in execution.get(
            "output_target_components", [output_components] * output_targets
        )
    ]
    thread_group = [int(value) for value in execution.get("thread_group", [1, 1, 1])]
    if any(sampler["filter"] not in ("point", "linear") for sampler in samplers):
        raise ToolchainError("unsupported sampler filter")
    if output_kind not in ("color", "depth"):
        raise ToolchainError(f"unsupported fuzz output: {output_kind}")
    if any(
        binding["profile"] not in (
            "projection", "random", "composition", "composition-fog", "hdr", "rect", "cluster", "main-light-cluster", "main-light-lights", "reflection",
            "bloom", "color-grade", "ao", "fsr-easu", "fsr-rcas", "index", "auto-hdr",
            "cloud", "cluster-culling",
            "hzb", "godrays", "volumetric-cluster", "volumetric-lights",
            "volumetric-frame", "material", "material-laser", "material-color",
            "material-impostor", "material-layers", "particle-techniques",
            "voxel-chunk", "voxel-materials", "decals",
        )
        for binding in constant_buffers
    ):
        raise ToolchainError("unsupported constant-buffer profile")
    if output_components < 1 or output_components > 4:
        raise ToolchainError("output component count must be between one and four")
    if output_targets < 1 or output_targets > 8:
        raise ToolchainError("output target count must be between one and eight")
    sparse = shader_stage == "pixel" and output_kind == "color"
    if (
        len(output_target_components) != output_targets
        or output_target_components[-1] == 0
        or any(value < (0 if sparse else 1) or value > 4 for value in output_target_components)
    ):
        raise ToolchainError(
            "expected 1..4 components per output, or 0 for an unused intermediate color slot"
        )
    if output_kind == "depth" and (output_components != 1 or output_target_components != [1]):
        raise ToolchainError("depth execution requires one single-channel target")
    if len(thread_group) != 3 or any(value < 1 for value in thread_group):
        raise ToolchainError("thread group must contain three positive sizes")
    harness_path = (
        harness
        or repository_root() / "build" / "gpu_diff" / "sm-gpu-diff.exe"
    )
    if not harness_path.is_file():
        raise ToolchainError(
            f"GPU harness not found at {harness_path}; "
            "run .\\scripts\\build-gpu-harness.ps1"
        )

    with tempfile.TemporaryDirectory(prefix="sm-gpu-fuzz-") as temporary:
        temporary_path = Path(temporary)
        # Freeze the inputs for both draws. Report the exact bytes handed to
        # the driver even if the corpus is being refreshed at the same time.
        baseline_path = temporary_path / "original.dxbc"
        baseline_path.write_bytes(baseline)
        candidate_path = temporary_path / "semantic.dxbc"
        candidate_path.write_bytes(candidate)
        if shader_stage in ("compute", "vertex"):
            vertex_path = None
            vertex_selector = None
        elif vertex is None:
            compiler = D3DCompiler()
            harness_name = str(execution["vertex_harness"])
            vertex_path = temporary_path / f"{harness_name}.dxbc"
            if harness_name == "mesh_material":
                vertex_bytecode = material_vertex(compiler, shader["defines"], source_name)
            elif harness_name == "fullscreen_gui":
                vertex_bytecode = fullscreen_gui_vertex(compiler, baseline)
            elif harness_name in ("fullscreen_uv", "fullscreen_packed_uv", "fullscreen_unscaled"):
                vertex_bytecode = fullscreen_uv_vertex(compiler, baseline)
            else:
                vertex_bytecode = compiler.compile(
                    VERTEX_HARNESSES[harness_name], "harnessVS", "vs_5_0"
                )
            vertex_path.write_bytes(vertex_bytecode)
            vertex_selector = f"harness:{harness_name}"
        else:
            vertex_selector = vertex["selector"]
            vertex_bytecode = (corpus / vertex["dxbc_path"]).read_bytes()
            if "dxbc_sha256" in vertex and hashlib.sha256(vertex_bytecode).hexdigest() != vertex["dxbc_sha256"]:
                raise ToolchainError(f"{vertex_selector}: vertex DXBC changed before execution")
            vertex_path = temporary_path / "vertex.dxbc"
            vertex_path.write_bytes(vertex_bytecode)
        if shader_stage == "pixel":
            check_stage_linkage(vertex_bytecode, baseline)
            check_stage_linkage(vertex_bytecode, candidate)
        # Both invocations must use the same device settings and input layout.
        shared = dict(
            seed=seed,
            width=width,
            height=height,
            dispatch_width=dispatch_width,
            dispatch_height=dispatch_height,
            textures=textures,
            smooth_texture_slots=smooth_texture_slots,
            monochrome_texture_slots=monochrome_texture_slots,
            structured_inputs=structured_inputs,
            structured_output_elements=structured_output_elements,
            structured_output_stride=structured_output_stride,
            structured_outputs=structured_outputs,
            samplers=samplers,
            constant_buffers=constant_buffers,
            output_kind=output_kind,
            output_components=output_components,
            output_targets=output_targets,
            output_target_components=output_target_components,
            texture_outputs=texture_outputs,
            shader_stage=shader_stage,
            thread_group=thread_group,
            warp=warp,
            driver_defaults=driver_defaults,
            bitwise=bitwise,
            game_samplers=game_samplers,
            fixture=fixture,
        )
        control = invoke_harness(
            harness_path, vertex_path, baseline_path, baseline_path,
            cases=min(cases, 8), absolute_tolerance=0.0, relative_tolerance=0.0,
            ulp_tolerance=0, failure_dir=None, **shared,
        )
        if not control["passed"]:
            raise ToolchainError(
                f"GPU control run exceeded its tolerance on the original shader "
                f"at case {control.get('failed_case')}, replay={control.get('replay')}"
            )
        comparison = invoke_harness(
            harness_path, vertex_path, baseline_path, candidate_path,
            cases=cases,
            absolute_tolerance=absolute_tolerance,
            relative_tolerance=relative_tolerance,
            ulp_tolerance=ulp_tolerance,
            failure_dir=failure_dir,
            **shared,
        )

    report = {
        "source_name": source_name,
        "vertex_selector": vertex_selector,
        f"{shader_stage}_selector": shader["selector"],
        "semantic_recipe": shader["semantic_recipe"],
        "semantic_execution": {
            "fixture": fixture,
            "texture_slots": [t.slot for t in textures],
            "texture_kinds": [t.kind for t in textures],
            "texture_mips": [t.mips for t in textures],
            "texture_slices": [t.slices for t in textures],
            "texture_sizes": [list(t.size) for t in textures],
            "smooth_texture_slots": smooth_texture_slots,
            "monochrome_texture_slots": monochrome_texture_slots,
            "structured_inputs": structured_inputs,
            "structured_output_elements": structured_output_elements,
            "structured_output_stride": structured_output_stride,
            "structured_outputs": structured_outputs,
            "samplers": samplers,
            "constant_buffers": constant_buffers,
            "output": output_kind,
            "output_components": output_components,
            "output_targets": output_targets,
            "output_target_components": output_target_components,
            "texture_outputs": texture_outputs,
            "thread_group": thread_group,
            "dispatch_width": dispatch_width,
            "dispatch_height": dispatch_height,
            "bitwise": bitwise,
            "ulp_tolerance": ulp_tolerance,
            "absolute_tolerance": absolute_tolerance,
            "relative_tolerance": relative_tolerance,
        },
        "baseline_dxbc_sha256": baseline_hash,
        "candidate_dxbc_sha256": hashlib.sha256(candidate).hexdigest(),
        "control": control,
        "comparison": comparison,
        "failure_directory": (
            str(failure_dir)
            if failure_dir and not comparison["passed"]
            else None
        ),
    }
    if shader_stage == "vertex":
        report["semantic_execution"] = {
            "kind": "mesh_vertex",
            "fixture": fixture,
            "texture_slots": [t.slot for t in textures],
            "output": "stream",
            "bitwise": bitwise,
            "ulp_tolerance": ulp_tolerance,
            "absolute_tolerance": absolute_tolerance,
            "relative_tolerance": relative_tolerance,
        }
    return report
