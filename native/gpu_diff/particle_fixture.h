// Particle vertex shaders use the same light grid and projection as the
// deferred pass. Their draw consists of four vertices per instance.
struct ParticleFixture {
    const Runner& runner;
    Options settings;
    bool enabled = false;
    UINT grid_slot = 0;
    ComPtr<ID3D11Buffer> grid;
    ComPtr<ID3D11ShaderResourceView> grid_view;
    std::vector<uint32_t> words;
    ComPtr<ID3D11SamplerState> comparison;

    ParticleFixture(const Runner& runner, uint64_t seed, UINT size) : runner(runner) {
        settings.width = settings.height = size;
        settings.seed = seed;
    }

    bool bind(const D3D11_SHADER_INPUT_BIND_DESC& resource) {
        const std::string name = resource.Name;
        if (resource.Type == D3D_SIT_CBUFFER) {
            if (name == "CB_TECH_DATA_VS") enabled = true;
            return true;
        }
        if (resource.BindCount != 1) return false;
        if (resource.Type == D3D_SIT_SAMPLER && name == "sShadowSamplerLinear") {
            if (runner.uses_game_samplers()) return resource.BindPoint == 12;
            D3D11_SAMPLER_DESC desc{};
            desc.Filter = D3D11_FILTER_COMPARISON_MIN_MAG_MIP_LINEAR;
            desc.AddressU = desc.AddressV = desc.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
            desc.ComparisonFunc = D3D11_COMPARISON_LESS_EQUAL;
            desc.MaxLOD = D3D11_FLOAT32_MAX;
            check(runner.device()->CreateSamplerState(&desc, &comparison), "CreateSamplerState(vertex)");
            runner.context()->VSSetSamplers(resource.BindPoint, 1, comparison.GetAddressOf());
            return true;
        }
        if (resource.Type != D3D_SIT_STRUCTURED || name != "sbVoxelLightIds") return false;
        grid_slot = resource.BindPoint;
        words.resize(16 * 33);
        D3D11_BUFFER_DESC desc{};
        desc.ByteWidth = static_cast<UINT>(words.size() * sizeof(uint32_t));
        desc.BindFlags = D3D11_BIND_SHADER_RESOURCE;
        desc.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
        desc.StructureByteStride = sizeof(uint32_t);
        check(runner.device()->CreateBuffer(&desc, nullptr, &grid), "CreateBuffer(vertex grid)");
        check(runner.device()->CreateShaderResourceView(grid.Get(), nullptr, &grid_view),
              "CreateShaderResourceView(vertex grid)");
        return true;
    }

    void update_grid(UINT batch) {
        if (!grid) return;
        // The near slice contains the billboard cluster in the first
        // batch. Start it with spotlights and cycle all eight light mixes.
        fill_deferred_clusters(words, batch + 4);
        runner.context()->UpdateSubresource(grid.Get(), 0, nullptr, words.data(), 0, 0);
        runner.context()->VSSetShaderResources(grid_slot, 1, grid_view.GetAddressOf());
    }

    void constants(std::vector<float>& data, const std::string& name, UINT slot,
                   UINT batch, SplitMix64& random) const {
        if (name == "CB_TECH_DATA_VS") {
            const auto set_uint = [&](UINT index, UINT value) {
                std::memcpy(&data.at(index), &value, sizeof(value));
            };
            for (UINT i = 0; i < 16; ++i) {
                UINT flags = ((batch + i) % 9) << 16;
                if (i & 1u) flags |= 0x20000000u;
                if (i & 2u) flags |= 0x00100000u;
                if ((i + batch) % 3 == 0) flags |= 0x01000000u;
                if ((i + batch) % 3 == 1) flags |= 0x04000000u;
                if ((i + batch) % 5 == 4) flags |= 0x08000000u;
                if ((i + batch) % 4 != 0) flags |= 0x00400000u;
                set_uint(i * 4, flags);
                data.at(i * 4 + 1) = random.unit() * 2.0f - 1.0f;
                set_uint(i * 4 + 2, static_cast<UINT>(random.next()));
                set_uint(i * 4 + 3, (batch * 17 + i) & 4095);
            }
            return;
        }
        ConstantProfile profile;
        if (name == "Cluster") profile = ConstantProfile::main_light_cluster;
        else if (name == "LightProps") profile = ConstantProfile::main_light_lights;
        else if (name == "CB_PROJECTION") profile = ConstantProfile::projection;
        else if (name == "CB_PERFRAME") profile = ConstantProfile::material;
        else throw std::runtime_error("unknown particle constant buffer " + name);

        ConstantBinding binding{slot, profile};
        auto values = runner.constant_values(binding, batch);
        set_deferred_constants(values.data(), binding, batch, settings);
        if (name == "CB_PROJECTION") {
            values[11 * 4 + 2] = -4.0f;
            values[15 * 4 + 2] = 4.0f;
        } else if (name == "CB_PERFRAME") {
            values[9 * 4 + 3] = 0.0f;
            for (size_t layer : {64u, 71u}) {
                values[(layer + 2) * 4] = 2.0f;
                values[(layer + 2) * 4 + 1] = 0.1f;
                values[(layer + 5) * 4 + 2] = -2.0f;
                values[(layer + 5) * 4 + 3] = 0.25f;
            }
        }
        if (data.size() > values.size()) throw std::runtime_error("particle block too large");
        std::copy_n(values.begin(), data.size(), data.begin());
    }
};
