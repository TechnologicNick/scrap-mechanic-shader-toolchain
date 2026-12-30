struct ComparisonStats {
    uint64_t compared_values = 0;
    uint64_t exact_values = 0;
    uint64_t signed_zero_differences = 0;
    uint64_t nan_bit_differences = 0;
    double max_absolute_error = 0.0;
    double max_relative_error = 0.0;
    uint32_t max_ulp_error = 0;

    void include(const ComparisonStats& batch) {
        compared_values += batch.compared_values;
        exact_values += batch.exact_values;
        signed_zero_differences += batch.signed_zero_differences;
        nan_bit_differences += batch.nan_bit_differences;
        max_absolute_error = std::max(max_absolute_error, batch.max_absolute_error);
        max_relative_error = std::max(max_relative_error, batch.max_relative_error);
        max_ulp_error = std::max(max_ulp_error, batch.max_ulp_error);
    }
};

struct Comparison : ComparisonStats {
    bool passed = true;
    uint64_t differing_values = 0;
    uint64_t differing_pixels = 0;
    size_t worst_index = 0;
    bool worst_integer = false;
    float worst_baseline = 0.0f;
    float worst_candidate = 0.0f;
};

// Readback order is target-major. Each target can have a different number
// of channels, followed by any structured UAVs in binding order.
struct OutputLocation {
    std::string label;
    size_t element;
    size_t component;
};

OutputLocation locate_output(const Options& options, size_t index) {
    if (options.depth_output) return {"SV_Depth", index, 0};
    if (options.texture_outputs) {
        const size_t pixels = static_cast<size_t>(options.width) * options.height;
        for (size_t t = 0; t < options.output_target_components.size(); ++t) {
            const size_t width = options.output_target_components[t];
            if (index < pixels * width) {
                const auto label = options.stage == ShaderStage::pixel ? "SV_Target" : "u";
                return {label + std::to_string(t) + "." + "xyzw"[index % width],
                        index / width, index % width};
            }
            index -= pixels * width;
        }
    }
    for (const auto& buffer : options.structured_outputs) {
        const size_t width = buffer.stride / sizeof(float);
        if (index < buffer.elements * width) {
            return {"u" + std::to_string(buffer.slot) + ".word" + std::to_string(index % width),
                    index / width, index % width};
        }
        index -= buffer.elements * width;
    }
    throw std::runtime_error("readback does not match the output layout");
}

// A structured UAV can interleave floats with bit masks in the same record.
// $Element in the original shader's reflection describes each field, including
// the byte offsets of nested members. Unrecognized or stripped data stays raw.
void mark_float_words(
    ID3D11ShaderReflectionType* type, size_t base, std::vector<bool>& words) {
    D3D11_SHADER_TYPE_DESC desc{};
    check(type->GetDesc(&desc), "GetDesc(structured field)");
    const size_t width = static_cast<size_t>(desc.Rows) * desc.Columns;
    for (UINT i = 0; i < std::max(1u, desc.Elements); ++i) {
        const size_t start = base + desc.Offset / sizeof(float) + i * width;
        if (desc.Members != 0) {
            for (UINT j = 0; j < desc.Members; ++j) {
                mark_float_words(type->GetMemberTypeByIndex(j), start, words);
            }
        } else if (desc.Type == D3D_SVT_FLOAT && start + width <= words.size()) {
            std::fill_n(words.begin() + start, width, false);
        }
    }
}

std::vector<bool> compute_integer_lanes(
    const Options& options, const std::vector<uint8_t>& bytecode) {
    if (options.structured_outputs.empty()) return {};
    ComPtr<ID3D11ShaderReflection> reflection;
    D3D11_SHADER_DESC desc{};
    if (SUCCEEDED(D3DReflect(bytecode.data(), bytecode.size(), IID_PPV_ARGS(&reflection)))) {
        check(reflection->GetDesc(&desc), "GetDesc(compute)");
    }
    std::vector<bool> lanes;
    if (options.texture_outputs) {
        const size_t pixels = static_cast<size_t>(options.width) * options.height;
        for (const auto width : options.output_target_components) {
            lanes.insert(lanes.end(), pixels * width, false);
        }
    }
    for (const auto& buffer : options.structured_outputs) {
        std::vector<bool> words(buffer.stride / sizeof(float), true);
        for (UINT i = 0; i < desc.BoundResources; ++i) {
            D3D11_SHADER_INPUT_BIND_DESC resource{};
            check(reflection->GetResourceBindingDesc(i, &resource), "GetResourceBindingDesc");
            if (resource.Type != D3D_SIT_UAV_RWSTRUCTURED || resource.BindPoint != buffer.slot)
                continue;
            if (resource.NumSamples != buffer.stride)
                throw std::runtime_error("structured UAV stride differs from shader reflection");
            auto* element = reflection->GetConstantBufferByName(resource.Name)->GetVariableByIndex(0);
            mark_float_words(element->GetType(), 0, words);
            break;
        }
        const size_t start = lanes.size();
        lanes.resize(start + words.size() * buffer.elements);
        for (size_t j = start; j < lanes.size(); ++j) lanes[j] = words[(j - start) % words.size()];
    }
    return lanes;
}

uint32_t raw_word(float value) {
    uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    return bits;
}

uint32_t ordered_float(float value) {
    const uint32_t bits = raw_word(value);
    if ((bits & 0x80000000u) != 0) {
        return 0x80000000u - (bits & 0x7fffffffu);
    }
    return 0x80000000u + bits;
}

Comparison compare_outputs(
    const std::vector<float>& baseline, const std::vector<float>& candidate,
    const Options& options, const std::vector<bool>& integer_lanes = {}) {
    if (baseline.size() != candidate.size()) {
        throw std::runtime_error("readback sizes differ");
    }
    Comparison result;
    result.compared_values = baseline.size();
    size_t previous_element = baseline.size();
    double worst_error = -1;
    for (size_t index = 0; index < baseline.size(); ++index) {
        const float first = baseline[index];
        const float second = candidate[index];
        if (std::memcmp(&first, &second, sizeof(float)) == 0) {
            ++result.exact_values;
            continue;
        }
        // Stream output and structured buffers can store integer bit patterns
        // that look like NaNs or the two representations of floating zero.
        const bool integer = !integer_lanes.empty() && integer_lanes[index % integer_lanes.size()];
        if (!integer) {
            const auto a = raw_word(first) & 0x7fffffffu;
            const auto b = raw_word(second) & 0x7fffffffu;
            if (a == 0 && b == 0) ++result.signed_zero_differences;
            if (a > 0x7f800000u && b > 0x7f800000u) {
                ++result.nan_bit_differences;
                if (!options.bitwise) continue;
            }
        }
        const double left = integer ? double(raw_word(first)) : double(first);
        const double right = integer ? double(raw_word(second)) : double(second);
        const bool finite = std::isfinite(left) && std::isfinite(right);
        const double absolute = finite ? std::abs(left - right)
                                       : std::numeric_limits<double>::infinity();
        const double scale = std::max(std::abs(left), std::abs(right));
        const double relative = finite && scale > 0.0 ? absolute / scale : absolute;
        uint32_t ulp = integer ? 0 : std::numeric_limits<uint32_t>::max();
        if (finite && !integer) {
            const uint32_t a = ordered_float(first);
            const uint32_t b = ordered_float(second);
            ulp = a > b ? a - b : b - a;
        }
        result.max_absolute_error = std::max(result.max_absolute_error, absolute);
        result.max_relative_error = std::max(result.max_relative_error, relative);
        result.max_ulp_error = std::max(result.max_ulp_error, ulp);
        if (!options.bitwise && !integer && finite && (ulp <= options.ulp_tolerance ||
            absolute <= options.absolute_tolerance + options.relative_tolerance * scale)) {
            continue;
        }
        if (absolute > worst_error) {
            worst_error = absolute;
            result.worst_index = index;
            result.worst_integer = integer;
            result.worst_baseline = first;
            result.worst_candidate = second;
        }
        result.passed = false;
        ++result.differing_values;
        const size_t component = options.stage == ShaderStage::vertex
            ? index % integer_lanes.size() : locate_output(options, index).component;
        if (index - component != previous_element) {
            previous_element = index - component;
            ++result.differing_pixels;
        }
    }
    return result;
}

// Repeat the failing inputs before any resource changes. The original
// comparison remains the verdict, even if a driver changes code paths.
std::string replay_report(
    const Options& options, const std::vector<float>& a, const std::vector<float>& b,
    const std::vector<float>& again_a, const std::vector<float>& again_b,
    const std::vector<bool>& integer_lanes = {}) {
    Options strict = options;
    strict.absolute_tolerance = strict.relative_tolerance = strict.ulp_tolerance = 0;
    const auto left = compare_outputs(a, again_a, strict, integer_lanes);
    const auto right = compare_outputs(b, again_b, strict, integer_lanes);
    const auto pair = compare_outputs(again_a, again_b, strict, integer_lanes);
    std::ostringstream report;
    report << "{\"baseline_changed_values\":" << left.differing_values
           << ",\"candidate_changed_values\":" << right.differing_values
           << ",\"pair_differing_values\":" << pair.differing_values
           << ",\"pair_max_ulp_error\":" << pair.max_ulp_error << "}";
    return report.str();
}

double error_number(double error) {
    return std::isfinite(error) ? error : -1.0;
}

std::string readback_number(float value, bool integer = false) {
    if (integer) return std::to_string(raw_word(value));
    if (std::isnan(value)) return "\"NaN\"";
    if (std::isinf(value)) return value > 0 ? "\"Infinity\"" : "\"-Infinity\"";
    std::ostringstream text;
    text << std::setprecision(17) << value;
    return text.str();
}

// Compare all stages with the same definition of exact, even when numeric
// tolerances allow a difference. Only the first failing batch is replayed.
void write_comparison(std::ostream& out, const Options& options,
                      const ComparisonStats& total, const Comparison& failure) {
    out << "  \"bitwise\": " << (options.bitwise ? "true" : "false") << ",\n"
        << "  \"compared_values\": " << total.compared_values << ",\n"
        << "  \"exact_values\": " << total.exact_values << ",\n"
        << "  \"signed_zero_differences\": " << total.signed_zero_differences << ",\n"
        << "  \"nan_bit_differences\": " << total.nan_bit_differences << ",\n"
        << "  \"max_absolute_error\": " << error_number(total.max_absolute_error) << ",\n"
        << "  \"max_relative_error\": " << error_number(total.max_relative_error) << ",\n"
        << "  \"max_ulp_error\": " << total.max_ulp_error;
    if (failure.passed) return;
    out << ",\n  \"differing_values\": " << failure.differing_values << ",\n"
        << (options.stage == ShaderStage::vertex
            ? "  \"differing_vertices\": " : "  \"differing_pixels\": ")
        << failure.differing_pixels << ",\n"
        << "  \"worst_value_index\": " << failure.worst_index << ",\n"
        << "  \"worst_baseline\": "
        << readback_number(failure.worst_baseline, failure.worst_integer) << ",\n"
        << "  \"worst_candidate\": "
        << readback_number(failure.worst_candidate, failure.worst_integer) << ",\n"
        << "  \"worst_baseline_bits\": " << raw_word(failure.worst_baseline) << ",\n"
        << "  \"worst_candidate_bits\": " << raw_word(failure.worst_candidate);
}
