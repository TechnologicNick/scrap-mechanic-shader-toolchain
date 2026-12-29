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

uint32_t ordered_float(float value) {
    uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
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
        // Stream output can carry palette indices or packed colors with NaN
        // bit patterns. They are integers even when both words look like NaNs.
        const bool integer = !integer_lanes.empty() && integer_lanes[index % integer_lanes.size()];
        if (!integer && std::isnan(first) && std::isnan(second)) {
            ++result.exact_values;
            continue;
        }
        const bool finite = std::isfinite(first) && std::isfinite(second);
        const double absolute = finite ? std::abs(static_cast<double>(first) - second)
                                       : std::numeric_limits<double>::infinity();
        const double scale = std::max(std::abs(static_cast<double>(first)),
                                      std::abs(static_cast<double>(second)));
        const double relative = finite && scale > 0.0 ? absolute / scale : absolute;
        uint32_t ulp = std::numeric_limits<uint32_t>::max();
        if (finite) {
            const uint32_t a = ordered_float(first);
            const uint32_t b = ordered_float(second);
            ulp = a > b ? a - b : b - a;
        }
        result.max_absolute_error = std::max(result.max_absolute_error, absolute);
        result.max_relative_error = std::max(result.max_relative_error, relative);
        result.max_ulp_error = std::max(result.max_ulp_error, ulp);
        if (!integer && finite && (ulp <= options.ulp_tolerance ||
            absolute <= options.absolute_tolerance + options.relative_tolerance * scale)) {
            continue;
        }
        if (absolute > worst_error) {
            worst_error = absolute;
            result.worst_index = index;
            result.worst_baseline = first;
            result.worst_candidate = second;
        }
        result.passed = false;
        ++result.differing_values;
        const size_t component = integer_lanes.empty()
            ? locate_output(options, index).component : index % integer_lanes.size();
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

std::string readback_number(float value) {
    if (std::isnan(value)) return "\"NaN\"";
    if (std::isinf(value)) return value > 0 ? "\"Infinity\"" : "\"-Infinity\"";
    std::ostringstream text;
    text << std::setprecision(17) << value;
    return text.str();
}
