// The renderer installs the same 16 entries on PS, VS and CS. Only s3
// follows the user's texture filtering setting. See docs/GAME-SAMPLERS.md.
D3D11_SAMPLER_DESC game_sampler(UINT slot, const std::string& filtering) {
    constexpr auto wrap = D3D11_TEXTURE_ADDRESS_WRAP;
    constexpr auto mirror = D3D11_TEXTURE_ADDRESS_MIRROR;
    constexpr auto clamp = D3D11_TEXTURE_ADDRESS_CLAMP;
    struct Address {
        D3D11_TEXTURE_ADDRESS_MODE u, v, w;
    };
    static constexpr Address modes[] = {
        {wrap, wrap, wrap}, {clamp, clamp, clamp}, {mirror, mirror, wrap}, // s0-2
        {wrap, wrap, wrap},                                              // s3
        {wrap, clamp, wrap}, {wrap, mirror, wrap},                       // s4-5
        {clamp, clamp, clamp}, {clamp, wrap, wrap}, {clamp, mirror, wrap},
        {mirror, wrap, wrap}, {mirror, clamp, wrap}, {mirror, mirror, mirror},
        {clamp, clamp, clamp}, {clamp, clamp, clamp},                     // s12-13
    };
    if (slot >= std::size(modes)) {
        throw std::runtime_error("unbound game sampler slot " + std::to_string(slot));
    }
    D3D11_SAMPLER_DESC desc{};
    desc.AddressU = modes[slot].u;
    desc.AddressV = modes[slot].v;
    desc.AddressW = modes[slot].w;
    desc.MaxAnisotropy = 1;
    desc.MaxLOD = D3D11_FLOAT32_MAX;
    if (slot >= 12) {
        desc.Filter = slot == 12 ? D3D11_FILTER_COMPARISON_MIN_MAG_MIP_LINEAR
                                 : D3D11_FILTER_COMPARISON_MIN_MAG_MIP_POINT;
        desc.ComparisonFunc = D3D11_COMPARISON_GREATER_EQUAL;
        return desc;
    }
    desc.Filter = slot < 3 ? D3D11_FILTER_MIN_MAG_MIP_POINT : D3D11_FILTER_MIN_MAG_MIP_LINEAR;
    desc.ComparisonFunc = D3D11_COMPARISON_GREATER;
    for (float& component : desc.BorderColor) component = 1.0f;
    if (slot == 3 && filtering != "trilinear") {
        if (filtering == "bilinear") {
            desc.Filter = D3D11_FILTER_MIN_MAG_LINEAR_MIP_POINT;
        } else {
            desc.Filter = D3D11_FILTER_ANISOTROPIC;
            if (filtering == "2x") desc.MaxAnisotropy = 2;
            else if (filtering == "4x") desc.MaxAnisotropy = 4;
            else if (filtering == "8x") desc.MaxAnisotropy = 8;
            else if (filtering == "16x") desc.MaxAnisotropy = 16;
            else throw std::runtime_error("invalid game texture filtering setting");
        }
    }
    return desc;
}

void bind_game_samplers(ID3D11Device* device, ID3D11DeviceContext* context, const Options& options) {
    for (const auto& sampler : options.samplers) {
        if (sampler.slot >= 14 || sampler.comparison != (sampler.slot >= 12)
            || sampler.point != (sampler.slot < 3 || sampler.slot == 13)) {
            throw std::runtime_error("fixture conflicts with game sampler s" + std::to_string(sampler.slot));
        }
    }
    std::array<ComPtr<ID3D11SamplerState>, 14> states;
    std::array<ID3D11SamplerState*, 16> bindings{};
    for (UINT slot = 0; slot < states.size(); ++slot) {
        auto desc = game_sampler(slot, options.game_samplers);
        check(device->CreateSamplerState(&desc, &states[slot]), "CreateSamplerState(game)");
        bindings[slot] = states[slot].Get();
    }
    context->PSSetSamplers(0, 16, bindings.data());
    context->VSSetSamplers(0, 16, bindings.data());
    context->CSSetSamplers(0, 16, bindings.data());
}

// Query the actual context after execution so a fixture cannot silently
// override a slot and still claim the renderer's settings.
void write_game_samplers(std::ostream& out, ID3D11DeviceContext* context, const Options& options) {
    if (options.game_samplers.empty()) return;
    out << ",\"game_samplers\":\"" << options.game_samplers << "\",\"sampler_states\":[";
    for (UINT slot = 0; slot < 16; ++slot) {
        ComPtr<ID3D11SamplerState> ps, vs, cs;
        context->PSGetSamplers(slot, 1, &ps);
        context->VSGetSamplers(slot, 1, &vs);
        context->CSGetSamplers(slot, 1, &cs);
        if (ps.Get() != vs.Get() || ps.Get() != cs.Get() || (ps.Get() != nullptr) != (slot < 14)) {
            throw std::runtime_error("game sampler binding changed at s" + std::to_string(slot));
        }
        if (slot) out << ",";
        if (!ps) {
            out << "null";
            continue;
        }
        D3D11_SAMPLER_DESC actual;
        ps->GetDesc(&actual);
        const auto expected = game_sampler(slot, options.game_samplers);
        if (actual.Filter != expected.Filter || actual.AddressU != expected.AddressU
            || actual.AddressV != expected.AddressV || actual.AddressW != expected.AddressW
            || actual.MipLODBias != 0 || actual.MinLOD != 0 || actual.MaxLOD != expected.MaxLOD
            || (slot >= 12 && actual.ComparisonFunc != expected.ComparisonFunc)
            || (actual.Filter == D3D11_FILTER_ANISOTROPIC && actual.MaxAnisotropy != expected.MaxAnisotropy)) {
            throw std::runtime_error("game sampler descriptor changed at s" + std::to_string(slot));
        }
        out << "{\"filter\":" << actual.Filter << ",\"address\":[" << actual.AddressU
            << "," << actual.AddressV << "," << actual.AddressW << "]";
        if (actual.Filter == D3D11_FILTER_ANISOTROPIC) out << ",\"anisotropy\":" << actual.MaxAnisotropy;
        if (slot >= 12) out << ",\"comparison\":" << actual.ComparisonFunc;
        out << "}";
    }
    out << "]";
}
