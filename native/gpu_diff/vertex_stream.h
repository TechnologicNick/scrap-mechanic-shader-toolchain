// D3D11 stream output captures the actual VS results, including vertices that
// clipping, interpolation, depth tests or pixel shader discard would hide.
// Included inside gpu_diff's private namespace alongside the comparison helpers.

#include "particle_fixture.h"

struct VertexStream {
    struct Field {
        std::string label;
        bool integer;
    };
    struct VertexMap {
        UINT slot;
        UINT slices;
        UINT channels;
        std::vector<float> texels;
        ComPtr<ID3D11Texture2D> texture;
        ComPtr<ID3D11ShaderResourceView> view;
    };

    ID3D11Device* device;
    ID3D11DeviceContext* context;
    ParticleFixture particles;
    ComPtr<ID3D11ShaderReflection> reflection;
    ComPtr<ID3D11Buffer> inputs, indices, stream, staging;
    std::vector<D3D11_INPUT_ELEMENT_DESC> layout;
    std::vector<D3D11_SO_DECLARATION_ENTRY> outputs;
    std::vector<Field> fields;
    std::vector<VertexMap> maps;
    std::array<std::vector<float>, D3D11_COMMONSHADER_CONSTANT_BUFFER_API_SLOT_COUNT> blocks;
    UINT input_stride = 0;
    UINT output_stride = 0;
    UINT vertices_per_instance = 0;
    bool billboard = false;
    bool spherical_impostor = false;
    bool tiled_surface = false;
    UINT first_vertex = 0;
    bool terrain = false;
    UINT terrain_layers = 0;
    static constexpr UINT batch_size = 64;
    static constexpr UINT map_size = 16;
    static constexpr UINT tile_size = 24 * 24;
    UINT input_rows() const { return tiled_surface ? 2 * tile_size : batch_size; }

    ComPtr<ID3D11Buffer> buffer(UINT bytes, UINT bind) const {
        D3D11_BUFFER_DESC desc{};
        desc.ByteWidth = bytes;
        desc.BindFlags = bind;
        desc.Usage = bind ? D3D11_USAGE_DEFAULT : D3D11_USAGE_STAGING;
        desc.CPUAccessFlags = bind ? 0 : D3D11_CPU_ACCESS_READ;
        ComPtr<ID3D11Buffer> result;
        check(device->CreateBuffer(&desc, nullptr, &result), "CreateBuffer(vertex)");
        return result;
    }

    VertexStream(const Runner& runner, const std::vector<uint8_t>& original, uint64_t seed)
        : device(runner.device()), context(runner.context()), particles(runner, seed, map_size) {
        check(D3DReflect(original.data(), original.size(),
                         IID_PPV_ARGS(&reflection)), "D3DReflect(vertex)");
        D3D11_SHADER_DESC desc{};
        check(reflection->GetDesc(&desc), "GetDesc(vertex)");
        for (UINT i = 0; i < desc.BoundResources; ++i) {
            D3D11_SHADER_INPUT_BIND_DESC resource{};
            check(reflection->GetResourceBindingDesc(i, &resource), "GetResourceBindingDesc");
            const std::string name = resource.Name;
            if (name == "CB_CHUNK") terrain = true;
            if (name == "CB_LINE") vertices_per_instance = 6;
            if (name == "CB_DECALS_OFFSET") vertices_per_instance = 1;
            if (name == "CB_IMPOSTORS") spherical_impostor = true;
            if (name == "CB_TILE_INFO") tiled_surface = true;
            if (name == "CB_CLUTTER_IMPOSTOR" || name == "CB_IMPOSTORS") vertices_per_instance = 4;
            if (particles.bind(resource)) continue;
            const bool cascades = name == "taCascades";
            const bool shadow = cascades || name == "tShadowAtlas";
            const auto dimension = cascades ? D3D_SRV_DIMENSION_TEXTURE2DARRAY : D3D_SRV_DIMENSION_TEXTURE2D;
            if (resource.Type != D3D_SIT_TEXTURE || resource.Dimension != dimension ||
                resource.BindCount != 1 ||
                (!shadow && name != "tPushMap" && name != "tPusher" && name != "tHeight")) {
                throw std::runtime_error("unsupported vertex fixture resource " + name);
            }
            D3D11_TEXTURE2D_DESC image{};
            image.Width = image.Height = map_size;
            image.ArraySize = cascades ? 4 : 1;
            image.MipLevels = image.SampleDesc.Count = 1;
            image.Format = shadow ? DXGI_FORMAT_R32_FLOAT : DXGI_FORMAT_R32G32B32A32_FLOAT;
            image.BindFlags = D3D11_BIND_SHADER_RESOURCE;
            VertexMap map;
            map.slot = resource.BindPoint;
            map.slices = image.ArraySize;
            map.channels = shadow ? 1 : 4;
            map.texels.resize(map_size * map_size * map.channels * map.slices);
            check(device->CreateTexture2D(&image, nullptr, &map.texture), "CreateTexture2D(vertex)");
            check(device->CreateShaderResourceView(map.texture.Get(), nullptr, &map.view),
                  "CreateShaderResourceView(vertex)");
            maps.push_back(std::move(map));
        }
        if (particles.enabled) vertices_per_instance = 4;
        bool vertex_id = false;
        for (UINT i = 0; i < desc.InputParameters; ++i) {
            D3D11_SIGNATURE_PARAMETER_DESC param{};
            check(reflection->GetInputParameterDesc(i, &param), "GetInputParameterDesc");
            if (param.SystemValueType == D3D_NAME_VERTEX_ID) vertex_id = true;
            if (param.SystemValueType != D3D_NAME_UNDEFINED) continue;
            const std::string name = param.SemanticName;
            if (name == "CD") billboard = true;
            if (name == "RECT") vertices_per_instance = 4;
            const auto format = param.ComponentType == D3D_REGISTER_COMPONENT_UINT32
                ? DXGI_FORMAT_R32G32B32A32_UINT
                : param.ComponentType == D3D_REGISTER_COMPONENT_SINT32
                ? DXGI_FORMAT_R32G32B32A32_SINT : DXGI_FORMAT_R32G32B32A32_FLOAT;
            layout.push_back({param.SemanticName, param.SemanticIndex, format, 0, input_stride,
                D3D11_INPUT_PER_VERTEX_DATA, 0});
            input_stride += 16;
        }
        // Keep generated vertex IDs within the actual corner tables. Detect
        // the layout before assigning step rates, regardless of input order.
        if (billboard) vertices_per_instance = 6;
        if (vertex_id && layout.empty()) vertices_per_instance = 3;
        if (vertices_per_instance) {
            for (auto& field : layout) {
                field.InputSlotClass = D3D11_INPUT_PER_INSTANCE_DATA;
                field.InstanceDataStepRate = 1;
            }
        }
        for (UINT i = 0; i < desc.OutputParameters; ++i) {
            D3D11_SIGNATURE_PARAMETER_DESC param{};
            check(reflection->GetOutputParameterDesc(i, &param), "GetOutputParameterDesc");
            // StartComponent is relative to each semantic, even if it occupies
            // the upper lanes of a shared output register in the DXBC.
            BYTE count = 0;
            for (BYTE mask = param.Mask; mask; mask >>= 1) count += mask & 1;
            if (terrain && std::string(param.SemanticName) == "TEXCOORD" &&
                (param.SemanticIndex == 3 || param.SemanticIndex == 4)) {
                terrain_layers += count;
            }
            outputs.push_back({0, param.SemanticName, param.SemanticIndex, 0, count, 0});
            for (BYTE lane = 0; lane < count; ++lane) {
                fields.push_back({param.SemanticName + std::to_string(param.SemanticIndex)
                    + "." + "xyzw"[lane], param.ComponentType != D3D_REGISTER_COMPONENT_FLOAT32});
            }
            output_stride += count * 4;
        }
        if ((!input_stride && !vertex_id) || !output_stride) {
            throw std::runtime_error("expected vertex attributes or SV_VertexID and at least one output");
        }
        if (input_stride) inputs = buffer(input_stride * input_rows(), D3D11_BIND_VERTEX_BUFFER);
        if (tiled_surface) {
            // A non-indexed draw still numbers SV_VertexID from zero even
            // with a nonzero start. Use absolute grid indices for this input.
            std::vector<uint32_t> grid(input_rows());
            for (UINT i = 0; i < input_rows(); ++i) grid[i] = i;
            indices = buffer(input_rows() * 4, D3D11_BIND_INDEX_BUFFER);
            context->UpdateSubresource(indices.Get(), 0, nullptr, grid.data(), 0, 0);
        }
        stream = buffer(output_stride * batch_size, D3D11_BIND_STREAM_OUTPUT);
        staging = buffer(output_stride * batch_size, 0);
    }

    struct Program {
        ComPtr<ID3D11InputLayout> layout;
        ComPtr<ID3D11VertexShader> vertex;
        ComPtr<ID3D11GeometryShader> capture;
    };

    Program program(const std::vector<uint8_t>& code) const {
        Program p;
        if (input_stride) {
            check(device->CreateInputLayout(layout.data(), static_cast<UINT>(layout.size()),
                  code.data(), code.size(), &p.layout), "CreateInputLayout(vertex)");
        }
        check(device->CreateVertexShader(code.data(), code.size(), nullptr,
              &p.vertex), "CreateVertexShader(vertex)");
        // The VS blob itself supplies the stream signature. No generated GS or PS.
        check(device->CreateGeometryShaderWithStreamOutput(
            code.data(), code.size(), outputs.data(), static_cast<UINT>(outputs.size()),
            &output_stride, 1, D3D11_SO_NO_RASTERIZED_STREAM, nullptr, &p.capture),
            "CreateGeometryShaderWithStreamOutput(vertex)");
        return p;
    }

    std::vector<float> draw(const Program& program, UINT count) const {
        const UINT offset = 0;
        context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_POINTLIST);
        context->IASetInputLayout(program.layout.Get());
        if (input_stride) context->IASetVertexBuffers(0, 1, inputs.GetAddressOf(), &input_stride, &offset);
        context->VSSetShader(program.vertex.Get(), nullptr, 0);
        context->GSSetShader(program.capture.Get(), nullptr, 0);
        context->SOSetTargets(1, stream.GetAddressOf(), &offset);
        ComPtr<ID3D11Query> query;
        const D3D11_QUERY_DESC query_desc{D3D11_QUERY_SO_STATISTICS, 0};
        check(device->CreateQuery(&query_desc, &query), "CreateQuery(stream output)");
        context->Begin(query.Get());
        if (vertices_per_instance) {
            const UINT instances = count / vertices_per_instance;
            const UINT tail = count % vertices_per_instance;
            if (instances) context->DrawInstanced(vertices_per_instance, instances, 0, 0);
            if (tail) context->DrawInstanced(tail, 1, 0, instances);
        } else if (tiled_surface) {
            context->IASetIndexBuffer(indices.Get(), DXGI_FORMAT_R32_UINT, 0);
            context->DrawIndexed(count, first_vertex, 0);
        } else {
            context->Draw(count, 0);
        }
        context->End(query.Get());
        context->SOSetTargets(0, nullptr, nullptr);
        context->CopyResource(staging.Get(), stream.Get());

        std::vector<float> result(fields.size() * count);
        D3D11_MAPPED_SUBRESOURCE mapped{};
        check(context->Map(staging.Get(), 0, D3D11_MAP_READ, 0, &mapped), "Map(stream output)");
        std::memcpy(result.data(), mapped.pData, result.size() * sizeof(float));
        context->Unmap(staging.Get(), 0);
        D3D11_QUERY_DATA_SO_STATISTICS stats{};
        HRESULT status;
        do {
            status = context->GetData(query.Get(), &stats, sizeof(stats), 0);
        } while (status == S_FALSE);
        check(status, "GetData(stream output)");
        if (stats.NumPrimitivesWritten != count || stats.PrimitivesStorageNeeded != count) {
            throw std::runtime_error("incomplete vertex stream capture");
        }
        return result;
    }

    // One coherent constant set per batch. Only the original binding names
    // determine the fixture, independent of how the lift spells the resources.
    void constants(SplitMix64& random, UINT batch) {
        particles.update_grid(batch);
        for (auto& map : maps) {
            for (float& x : map.texels) x = random.unit();
            const UINT row = map_size * map.channels;
            for (UINT slice = 0; slice < map.slices; ++slice) {
                context->UpdateSubresource(map.texture.Get(), slice, nullptr,
                    map.texels.data() + row * map_size * slice, row * sizeof(float), 0);
            }
            context->VSSetShaderResources(map.slot, 1, map.view.GetAddressOf());
        }
        D3D11_SHADER_DESC desc{};
        check(reflection->GetDesc(&desc), "GetDesc(constants)");
        for (UINT i = 0; i < desc.BoundResources; ++i) {
            D3D11_SHADER_INPUT_BIND_DESC resource{};
            check(reflection->GetResourceBindingDesc(i, &resource), "GetResourceBindingDesc");
            if (resource.Type != D3D_SIT_CBUFFER) continue;
            D3D11_SHADER_BUFFER_DESC cb{};
            check(reflection->GetConstantBufferByName(resource.Name)->GetDesc(&cb), "GetDesc(buffer)");
            auto& data = blocks.at(resource.BindPoint);
            data.resize(cb.Size / 4);
            for (float& x : data) x = 0.125f + random.unit() * 0.75f;
            const auto set_uint = [&](size_t offset, uint32_t value) {
                std::memcpy(&data.at(offset), &value, sizeof(value));
            };
            const std::string name = resource.Name;
            if (particles.enabled) {
                particles.constants(data, name, resource.BindPoint, batch, random);
            } else if (name == "CB_TRANSFORMS" || name == "CB_BONES" || name == "CB_PROJECTION") {
                if (name == "CB_PROJECTION" && data.size() < 54 * 4)
                    throw std::runtime_error("short mesh projection buffer");
                const size_t matrices = name == "CB_PROJECTION" ? 12 : data.size() / 16;
                for (size_t j = 0; j < matrices; ++j) {
                    float* m = data.data() + j * 16;
                    for (size_t k = 0; k < 16; ++k) {
                        m[k] = (k % 5 == 0 ? 1.0f : 0.0f) + (random.unit() - 0.5f) * 0.2f;
                    }
                    m[3] = m[7] = m[11] = 0.0f;
                    m[15] = 1.0f;
                    for (size_t k = 12; k < 15; ++k) m[k] = random.unit() * 2.0f - 1.0f;
                }
                if (name == "CB_PROJECTION") {
                    data[11] = -1.0f;
                    if (vertices_per_instance == 6 && !billboard && batch % 3 == 0) {
                        // Keep the first ribbon on the view axis. Its side
                        // vector must use the camera-up fallback.
                        for (size_t j = 0; j < 16; ++j) data[32 + j] = j % 5 == 0 ? 1.0f : 0.0f;
                    }
                    data[11 * 4 + 2] = -12.0f;
                    set_uint(51 * 4, 1920);
                    set_uint(51 * 4 + 1, 1080);
                    data[51 * 4 + 2] = 1.0f / 1920;
                    data[51 * 4 + 3] = 1.0f / 1080;
                    for (int axis = 0; axis < 2; ++axis) {
                        auto& scale = data[53 * 4 + axis];
                        if (batch % 3 == 0) scale = 1.0f;
                        data[53 * 4 + 2 + axis] = 1.0f / scale;
                    }
                }
            } else if (name == "CB_DECALS_OFFSET") {
                set_uint(0, ((batch + 1) * batch_size) % 512);
            } else if (name == "cb" && layout.empty() && data.size() >= 4) {
                // SMAA_RT_METRICS packs reciprocal and absolute dimensions.
                data[2] = float(640 + (batch % 7) * 320);
                data[3] = data[2] * 0.5625f;
                data[0] = 1.0f / data[2];
                data[1] = 1.0f / data[3];
            } else if (name == "CB_PERFRAME") {
                if (data.size() < 77 * 4) throw std::runtime_error("short mesh frame buffer");
                data[7 * 4] = batch % 2 ? 2.0f + random.unit() * 12.0f : 3.14159265f;
                data[9 * 4 + 3] = 0.0f;
                // Keep both in-bounds and out-of-bounds vertices, with the
                // push volume crossing the transformed mesh in height.
                data[40] = data[41] = -3.0f;
                data[42] = data[43] = 1.0f / 6.0f;
                data[44] = 4.0f;
                data[45] = -2.0f;
                set_uint(46, map_size);
                data[48] = float(map_size);
                set_uint(49, map_size);
                data[50] = 4.0f;
                data[51] = 0.5f;
                if (batch % 3) data[50 * 4] = float((batch % 3) * 112);
                for (size_t layer = 64; layer <= 71; layer += 7) {
                    data[(layer + 2) * 4] = 4.0f;
                    data[(layer + 2) * 4 + 1] = 0.0625f;
                    data[(layer + 5) * 4 + 2] = -2.0f;
                    data[(layer + 5) * 4 + 3] = 0.125f;
                }
            } else if (name == "CB_CHUNK") {
                if (data.size() < 19 * 4) throw std::runtime_error("short voxel chunk buffer");
                set_voxel_chunk(data.data(), batch);
            } else if (name == "CB_VOXEL_TERRAIN") {
                set_uint(0, ((batch % 4) << 6) | (batch % 2 ? 0x2au : 0x15u));
            } else if (name == "CB_SURFACE_INFO") {
                const UINT width = 8 + batch % 41;
                set_uint(0, width);
                data.at(1) = 1.0f / float(width - 1);
            } else if (name == "CB_TILE_INFO") {
                // Straddle the tile boundary on the first batch. Then visit
                // every row of both grids with distinct edge stitching flags.
                first_vertex = batch == 0 ? tile_size - batch_size / 2
                    : ((batch - 1) * batch_size) % (2 * tile_size);
                set_uint(3, 5);
                set_uint(7, 10);
            } else if (name == "CB_SLANT") {
                data.at(0) = (batch % 3 == 2 ? -1.0f : 1.0f) * random.unit() * 0.1f;
            } else if (name == "CB_PICKING" || name == "CB_PAINT_PALETTE") {
                for (float& x : data) {
                    const uint32_t bits = static_cast<uint32_t>(random.next());
                    std::memcpy(&x, &bits, sizeof(bits));
                }
            } else if (name == "CB_LASER_DISPLACEMENT") {
                // Both flicker gates open when frequency * time is near -pi/2.
                if (data.size() < 16) throw std::runtime_error("short laser displacement buffer");
                data[8] = batch % 2 ? 0.0f : -0.5f;
                data[9] = 0.0f;
                data[11] = 5.0f;
            }
            auto binding = buffer(cb.Size, D3D11_BIND_CONSTANT_BUFFER);
            context->UpdateSubresource(binding.Get(), 0, nullptr, data.data(), 0, 0);
            context->VSSetConstantBuffers(resource.BindPoint, 1, binding.GetAddressOf());
        }
    }

    std::vector<uint32_t> vertices(SplitMix64& random, UINT batch) const {
        if (!input_stride) return {};
        std::vector<uint32_t> words(input_rows() * input_stride / 4);
        const bool slant = std::any_of(layout.begin(), layout.end(), [](const auto& input) {
            return std::string(input.SemanticName) == "ORIENT";
        });
        for (UINT i = 0; i < input_rows(); ++i) {
            for (const auto& input : layout) {
                const std::string name = input.SemanticName;
                auto dest = words.data() + (input_stride * i + input.AlignedByteOffset) / 4;
                auto bits = [&]() { return static_cast<uint32_t>(random.next()); };
                auto signed_unit = [&]() { return random.unit() * 2.0f - 1.0f; };
                const UINT sizeY = 1 + (i % 8), sizeZ = 1 + (i / 8);
                if (name == "VS_TECH_INDEX") {
                    dest[0] = i % (batch_size / 4);
                } else if (spherical_impostor && name == "DATA") {
                    dest[0] = bits() % 256u;
                    dest[1] = bits();
                } else if (tiled_surface && name == "COLOR") {
                    for (int j = 0; j < 3; ++j) dest[j] = bits() & 255u;
                    dest[3] = 1u << (i % 4);
                } else if (terrain && name == "POSITION") {
                    for (int j = 0; j < 2; ++j) dest[j] = bits() % (126u * 8);
                } else if (name == "LODDATA") {
                    // Matched levels and both complete and partial adjacency.
                    const UINT level = (batch + (i % 5 == 0)) % 4;
                    dest[0] = (level << 6) | i;
                    for (int j = 1; j < 4; ++j) dest[j] = (bits() & 255u) - 128u;
                } else if (name == "MATERIAL" && terrain_layers) {
                    const UINT a = voxel_surface(i % terrain_layers, batch);
                    const UINT b = voxel_surface((i + 1) % terrain_layers, batch);
                    dest[0] = (a << 20) | (b << 26) | ((bits() & 255u) << 10) | (bits() & 255u);
                } else if (name == "POSITION" && input.Format == DXGI_FORMAT_R32G32B32A32_SINT) {
                    // Quarter-unit block grid with all six faces and four corners.
                    for (int j = 0; j < 3; ++j) dest[j] = bits() % 65u - 32u;
                    dest[3] = (bits() & 1023u) | ((i % 6) << 10) | (((i / 6) % 4) << 14);
                } else if (name == "COLORNORMALTILING") {
                    dest[0] = (bits() & 0xffffff00u) | (i % 6);
                } else if (slant && name == "ORIENT") {
                    // Opposite signs of the same axis may not meet at a corner.
                    dest[0] = (i + batch) % 6;
                    dest[1] = (i + batch + 1) % 6;
                    if (dest[0] + dest[1] == 5) dest[1] = (dest[1] + 1) % 6;
                    dest[2] = (i + batch) & 1;
                } else if (slant && name == "INDICES") {
                    // Exercise the sloped face for all 8 x 8 choices in one
                    // batch. Other batches rotate through each flat side.
                    dest[0] = batch % 3 == 0 ? 8u : (i + batch) % 4;
                    dest[1] = dest[0] == 2 || dest[0] == 3 ? 5 : 3;
                } else if (name == "TEXTURE_INDEX_SIZE_XYZ") {
                    dest[0] = ((1 + bits() % 8) << 24) | (sizeY << 16) | (sizeZ << 8) | (i % 6);
                } else if (name == "COLOR_SIZE_X") {
                    dest[0] = (bits() & 0xffffff00u) | (1 + bits() % 8);
                } else if (name == "SIZE_YZ") {
                    dest[0] = (sizeY << 4) | sizeZ;
                } else if (name == "TRANSFORMINDEX_SHAKE") {
                    dest[0] = (bits() & 1023u) | (i << 10);
                } else if (((slant || billboard) && name == "COLOR") || name == "COLOR_INDEX") {
                    dest[0] = bits();
                } else if (name == "POSX" || name == "POSY" || name == "POSZ") {
                    dest[0] = bits() % 65u - 32u;
                } else if (name == "LTWPACKED" || (slant && name == "ROTATION")) {
                    // Two perpendicular quarter-unit directions out of six.
                    const UINT right = i % 6;
                    UINT up = (i / 6) % 4;
                    if (up >= std::min(right, 5u - right)) ++up;
                    if (up >= std::max(right, 5u - right)) ++up;
                    if (slant) {
                        dest[0] = right | (up << 4);
                    } else {
                        for (int j = 0; j < 3; ++j) dest[j] = bits() % 65u - 32u;
                        dest[3] = right | (up << 4);
                    }
                } else if (name == "INSTANCE_DATA") {
                    dest[0] = bits();
                    dest[1] = (bits() & 1023u) | ((bits() % 40u) << 10)
                        | ((bits() % 1000u) << 16) | ((i & 63u) << 26);
                    dest[2] = bits();
                    dest[3] = (bits() & 65535u) | ((i % 16) << 16);
                } else if (name == "INDICES") {
                    for (int j = 0; j < 4; ++j) dest[j] = bits() % 24u;
                } else if (input.Format != DXGI_FORMAT_R32G32B32A32_FLOAT) {
                    for (int j = 0; j < 4; ++j) dest[j] = bits() % 8u;
                } else {
                    std::array<float, 4> v{random.unit(), random.unit(), random.unit(), random.unit()};
                    if (name == "POSITION") {
                        v = {signed_unit() * 3, signed_unit() * 2, signed_unit() * 2, 1};
                    } else if (name == "CD" && input.SemanticIndex == 0) {
                        v = {signed_unit() * 3, signed_unit() * 3, signed_unit() * 3, float(i % 6)};
                    } else if (name == "CD" && input.SemanticIndex == 1) {
                        const float size = batch % 2 ? 2.0f : 48.0f;
                        v = {v[0] * size, v[1] * size, float(bits() % 1024u), 0};
                    } else if (name == "CD" && input.SemanticIndex == 3) {
                        v = {signed_unit(), signed_unit(), 0, 0};
                    } else if (name == "OFFSET") {
                        v = {signed_unit(), signed_unit(), signed_unit(), 0};
                    } else if (name == "SCALE") {
                        v[0] = 1.0f + 32.0f * v[0];
                    } else if (name == "POSITION_A" || name == "POSITION_B") {
                        v = {signed_unit() * 4, signed_unit() * 4, signed_unit() * 3, 1};
                        if (i == 0) v = {0, 0, name == "POSITION_A" ? 0.0f : 2.0f, 1};
                    } else if (tiled_surface && name == "NORMAL") {
                        for (auto& value : v) value = signed_unit() * 0.7f;
                    } else if (spherical_impostor && name == "VIEW_DIR") {
                        // Sweep through all seven latitude rings, including
                        // the terminal neighbor lookup above the final pole.
                        const float polar = (float((i + batch) % 7) + random.unit()) * 0.44879895f;
                        const float azimuth = signed_unit() * 3.14159265f;
                        v = {std::sin(polar) * std::sin(azimuth), -std::cos(polar),
                             std::sin(polar) * std::cos(azimuth), 0};
                    } else if (spherical_impostor && name == "POS") {
                        v = {signed_unit() * 5, signed_unit() * 5, 0, 0};
                    } else if (name == "POS_ROT") {
                        v = {signed_unit() * 3, signed_unit() * 3, signed_unit() * 2,
                             signed_unit() * 3.14159265f};
                        if (i == 2 && batch == 0) v = {0, 0, 1.5f, v[3]};
                        if ((i + batch) % 7 == 6) v[2] -= 140.0f;
                    } else if (name == "SIZE") {
                        v[0] = signed_unit() * 2;
                        v[1] = signed_unit() * 2;
                    } else if (name == "ORIENTATION") {
                        float norm = 0.0f;
                        for (auto& x : v) { x = signed_unit(); norm += x * x; }
                        for (auto& x : v) x /= std::sqrt(norm);
                        // Line up with the viewer closely enough to produce
                        // a partial axial fade without degenerating the cross.
                        if (i == 2 && batch == 0) v = {0, 0.2f, std::sqrt(0.96f), 0};
                    } else if (name == "WORLD_POSITION_XY") {
                        v = {signed_unit() * 4, signed_unit() * 4, 0, 0};
                    } else if (name == "WORLD_NORMAL_POSITION_Z") {
                        // Height, octahedral slope and an integer-valued float seed.
                        v[0] = signed_unit();
                        v[3] = float(bits() & 65535u);
                    } else if (name == "LTW" || name == "NOR") {
                        v = {signed_unit() * 0.1f, signed_unit() * 0.1f,
                             signed_unit() * 0.1f, signed_unit() * 4};
                        v.at(input.SemanticIndex) += 1.0f;
                        if (spherical_impostor && input.SemanticIndex == 1) v[3] *= 0.025f;
                    } else if (name == "WEIGHTS") {
                        const float sum = v[0] + v[1] + v[2] + v[3];
                        for (float& x : v) x /= sum;
                    } else if (name == "TANGENT") {
                        v[3] = static_cast<float>(i & 1);
                    }
                    std::memcpy(dest, v.data(), sizeof(v));
                }
            }
        }
        context->UpdateSubresource(inputs.Get(), 0, nullptr, words.data(), 0, 0);
        return words;
    }
};

int run_vertex_cases(const Options& options, const Runner& runner) {
    const auto original = read_binary(options.baseline);
    VertexStream stream(runner, original, options.seed);
    const auto baseline = stream.program(original);
    const auto candidate = stream.program(read_binary(options.candidate));
    SplitMix64 random{options.seed};
    const size_t width = stream.fields.size();
    uint64_t exact = 0;
    UINT tested = 0;
    std::string failed, replay;
    size_t failed_case = 0;
    std::vector<bool> integer_lanes;
    for (const auto& field : stream.fields) integer_lanes.push_back(field.integer);
    double max_error = 0;
    uint32_t max_ulp = 0;
    while (tested < options.cases) {
        const UINT count = std::min(options.cases - tested, VertexStream::batch_size);
        stream.constants(random, tested / VertexStream::batch_size);
        auto input = stream.vertices(random, tested / VertexStream::batch_size);
        auto a = stream.draw(baseline, count);
        auto b = stream.draw(candidate, count);
        auto comparison = compare_outputs(a, b, options, integer_lanes);
        max_error = std::max(max_error, comparison.max_absolute_error);
        max_ulp = std::max(max_ulp, comparison.max_ulp_error);
        exact += comparison.exact_values;
        if (!comparison.passed) {
            failed = stream.fields[comparison.worst_index % width].label;
            failed_case = tested + comparison.worst_index / width;
            const auto again_a = stream.draw(baseline, count);
            const auto again_b = stream.draw(candidate, count);
            replay = replay_report(options, a, b, again_a, again_b, integer_lanes);
            if (!options.failure_dir.empty()) {
                std::filesystem::create_directories(options.failure_dir);
                for (size_t slot = 0; slot < stream.blocks.size(); ++slot) {
                    if (stream.blocks[slot].empty()) continue;
                    write_raw(options.failure_dir / ("b" + std::to_string(slot) + ".bin"),
                              stream.blocks[slot]);
                }
                write_raw(options.failure_dir / "vertices.bin", input);
                if (!stream.particles.words.empty()) {
                    auto file = "t" + std::to_string(stream.particles.grid_slot) + ".bin";
                    write_raw(options.failure_dir / file, stream.particles.words);
                }
                for (const auto& map : stream.maps) {
                    write_raw(options.failure_dir / ("t" + std::to_string(map.slot) + ".bin"),
                              map.texels);
                }
                write_raw(options.failure_dir / "baseline.stream", a);
                write_raw(options.failure_dir / "candidate.stream", b);
                write_raw(options.failure_dir / "baseline.dxbc", original);
                write_raw(options.failure_dir / "candidate.dxbc", read_binary(options.candidate));
            }
        }
        tested += count;
        if (!failed.empty()) break;
    }
    std::cout << std::setprecision(17)
              << "{\"stage\":\"vertex\",\"passed\":" << (failed.empty() ? "true" : "false")
              << ",\"adapter\":\"" << json_escape(runner.adapter_name()) << "\""
              << ",\"driver\":\"" << (options.warp ? "warp" : "hardware") << "\""
              << ",\"device_flags\":" << options.device_flags()
              << ",\"seed\":" << options.seed << ",\"requested_cases\":" << options.cases
              << ",\"tested_cases\":" << tested << ",\"compared_values\":" << tested * width
              << ",\"components_per_vertex\":" << width
              << ",\"exact_values\":" << exact << ",\"max_ulp_error\":" << max_ulp
              << ",\"max_absolute_error\":" << error_number(max_error)
              << ",\"failed_semantic\":\"" << json_escape(failed) << "\"";
    if (!failed.empty()) {
        std::cout << ",\"failed_case\":" << failed_case << ",\"replay\":" << replay;
    }
    std::cout << "}\n";
    return failed.empty() ? 0 : 2;
}
