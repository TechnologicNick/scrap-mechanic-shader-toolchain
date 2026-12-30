#include <d3d11.h>
#include <d3dcompiler.h>
#include <dxgi.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <limits>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using Microsoft::WRL::ComPtr;

namespace {

enum class ConstantProfile {
    projection,
    random,
    material,
    material_laser,
    material_color,
    material_impostor,
    material_layers,
    decals,
    particle_techniques,
    voxel_chunk,
    voxel_materials,
    composition,
    composition_fog,
    hdr,
    rect,
    cluster,
    main_light_cluster,
    main_light_lights,
    reflection,
    bloom,
    color_grade,
    ao,
    fsr_easu,
    fsr_rcas,
    index,
    auto_hdr,
    cloud,
    cluster_culling,
    hzb,
    godrays,
    volumetric_cluster,
    volumetric_lights,
    volumetric_frame,
};

struct ConstantBinding {
    uint32_t slot;
    ConstantProfile profile;
};

struct SamplerBinding {
    uint32_t slot;
    bool point;
    bool comparison = false;
};

enum class TextureKind {
    two_d,
    three_d,
    two_d_array,
    cube,
    cube_array,
};

enum class ShaderStage {
    vertex,
    pixel,
    compute,
};

struct TextureBinding {
    uint32_t slot;
    TextureKind kind;
    uint32_t mip_levels;
    uint32_t slices = 0;
    uint32_t width = 0;
    uint32_t height = 0;
};

enum class StructuredInputProfile {
    random,
    zero,
    volumetric,
    main_light,
};

struct StructuredInputBinding {
    uint32_t slot;
    uint32_t elements;
    uint32_t stride = sizeof(uint32_t);
    StructuredInputProfile profile = StructuredInputProfile::random;
};

enum class StructuredOutputProfile {
    zero,
    hdr_feedback,
    hdr_setting,
};

struct StructuredOutputBinding {
    uint32_t slot;
    uint32_t elements;
    uint32_t stride = sizeof(uint32_t);
    StructuredOutputProfile profile = StructuredOutputProfile::zero;
};

struct Options {
    ShaderStage stage = ShaderStage::pixel;
    std::string fixture;
    std::filesystem::path vertex;
    std::filesystem::path baseline;
    std::filesystem::path candidate;
    std::filesystem::path failure_dir;
    std::filesystem::path capture_dir;
    std::optional<uint32_t> glass_alpha_word;
    uint32_t glass_buffer_slot = 0;
    uint32_t width = 64;
    uint32_t height = 64;
    uint32_t dispatch_width = 0;
    uint32_t dispatch_height = 0;
    uint32_t cases = 256;
    uint64_t seed = 0x534D465841413031ull;
    double absolute_tolerance = 0.0;
    double relative_tolerance = 0.0;
    uint32_t ulp_tolerance = 0;
    bool bitwise = false;
    std::vector<TextureBinding> textures = {{0, TextureKind::two_d, 1}};
    std::vector<uint32_t> smooth_texture_slots;
    std::vector<uint32_t> monochrome_texture_slots;
    std::vector<StructuredInputBinding> structured_inputs;
    uint32_t structured_output_elements = 0;
    uint32_t structured_output_stride = sizeof(uint32_t);
    std::vector<StructuredOutputBinding> structured_outputs;
    std::vector<SamplerBinding> samplers = {{6, false, false}};
    std::string game_samplers;
    std::vector<ConstantBinding> constant_buffers = {
        {5, ConstantProfile::projection}};
    bool depth_output = false;
    bool texture_outputs = true;
    uint32_t output_components = 4;
    uint32_t output_targets = 1;
    std::vector<uint32_t> output_target_components;
    std::array<uint32_t, 3> thread_group = {1, 1, 1};
    bool warp = false;
    bool driver_defaults = false;
    bool device_info = false;

    UINT device_flags() const {
        // On hardware, repeated draws of identical DXBC sometimes diverged
        // even after a long warmup. Request stable execution from the first
        // draw. Keep WARP's worker threads and an explicit hardware control.
        return (warp || driver_defaults) ? 0u : static_cast<UINT>(
            D3D11_CREATE_DEVICE_PREVENT_INTERNAL_THREADING_OPTIMIZATIONS);
    }
};

struct SplitMix64 {
    uint64_t state;

    uint64_t next() {
        uint64_t value = (state += 0x9E3779B97F4A7C15ull);
        value = (value ^ (value >> 30)) * 0xBF58476D1CE4E5B9ull;
        value = (value ^ (value >> 27)) * 0x94D049BB133111EBull;
        return value ^ (value >> 31);
    }

    float unit() {
        return static_cast<float>(next() >> 40) * (1.0f / 16777216.0f);
    }
};

void check(HRESULT result, const char* operation) {
    if (FAILED(result)) {
        std::ostringstream message;
        message << operation << " failed with HRESULT 0x" << std::hex
                << static_cast<uint32_t>(result);
        throw std::runtime_error(message.str());
    }
}

std::vector<uint8_t> read_binary(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary | std::ios::ate);
    if (!stream) {
        throw std::runtime_error("cannot open shader bytecode: " + path.string());
    }
    const auto size = stream.tellg();
    if (size <= 0) {
        throw std::runtime_error("empty shader bytecode: " + path.string());
    }
    std::vector<uint8_t> bytes(static_cast<size_t>(size));
    stream.seekg(0);
    stream.read(reinterpret_cast<char*>(bytes.data()), size);
    if (!stream) {
        throw std::runtime_error("cannot read shader bytecode: " + path.string());
    }
    return bytes;
}

uint64_t parse_u64(const std::string& text) {
    size_t end = 0;
    const uint64_t value = std::stoull(text, &end, 0);
    if (end != text.size()) {
        throw std::runtime_error("invalid integer: " + text);
    }
    return value;
}

double parse_double(const std::string& text) {
    size_t end = 0;
    const double value = std::stod(text, &end);
    if (end != text.size() || !std::isfinite(value) || value < 0.0) {
        throw std::runtime_error("invalid non-negative number: " + text);
    }
    return value;
}

ConstantProfile parse_constant_profile(const std::string& profile) {
    if (profile == "projection") return ConstantProfile::projection;
    if (profile == "random") return ConstantProfile::random;
    if (profile == "material") return ConstantProfile::material;
    if (profile == "material-laser") return ConstantProfile::material_laser;
    if (profile == "material-color") return ConstantProfile::material_color;
    if (profile == "material-impostor") return ConstantProfile::material_impostor;
    if (profile == "material-layers") return ConstantProfile::material_layers;
    if (profile == "decals") return ConstantProfile::decals;
    if (profile == "particle-techniques") return ConstantProfile::particle_techniques;
    if (profile == "voxel-chunk") return ConstantProfile::voxel_chunk;
    if (profile == "voxel-materials") return ConstantProfile::voxel_materials;
    if (profile == "composition") return ConstantProfile::composition;
    if (profile == "composition-fog") return ConstantProfile::composition_fog;
    if (profile == "hdr") return ConstantProfile::hdr;
    if (profile == "rect") return ConstantProfile::rect;
    if (profile == "cluster") return ConstantProfile::cluster;
    if (profile == "main-light-cluster") return ConstantProfile::main_light_cluster;
    if (profile == "main-light-lights") return ConstantProfile::main_light_lights;
    if (profile == "reflection") return ConstantProfile::reflection;
    if (profile == "bloom") return ConstantProfile::bloom;
    if (profile == "color-grade") return ConstantProfile::color_grade;
    if (profile == "ao") return ConstantProfile::ao;
    if (profile == "fsr-easu") return ConstantProfile::fsr_easu;
    if (profile == "fsr-rcas") return ConstantProfile::fsr_rcas;
    if (profile == "index") return ConstantProfile::index;
    if (profile == "auto-hdr") return ConstantProfile::auto_hdr;
    if (profile == "cloud") return ConstantProfile::cloud;
    if (profile == "cluster-culling") return ConstantProfile::cluster_culling;
    if (profile == "hzb") return ConstantProfile::hzb;
    if (profile == "godrays") return ConstantProfile::godrays;
    if (profile == "volumetric-cluster") return ConstantProfile::volumetric_cluster;
    if (profile == "volumetric-lights") return ConstantProfile::volumetric_lights;
    if (profile == "volumetric-frame") return ConstantProfile::volumetric_frame;
    throw std::runtime_error(
        "unsupported constant-buffer profile");
}

StructuredInputProfile parse_structured_input_profile(
    const std::string& profile) {
    if (profile == "random") return StructuredInputProfile::random;
    if (profile == "zero") return StructuredInputProfile::zero;
    if (profile == "volumetric") return StructuredInputProfile::volumetric;
    if (profile == "main-light") return StructuredInputProfile::main_light;
    throw std::runtime_error("unknown structured input profile: " + profile);
}

StructuredOutputProfile parse_structured_output_profile(
    const std::string& profile) {
    if (profile == "zero") return StructuredOutputProfile::zero;
    if (profile == "hdr-feedback") return StructuredOutputProfile::hdr_feedback;
    if (profile == "hdr-setting") return StructuredOutputProfile::hdr_setting;
    throw std::runtime_error("unknown structured output profile: " + profile);
}

const char* constant_profile_name(ConstantProfile profile) {
    switch (profile) {
    case ConstantProfile::projection: return "projection";
    case ConstantProfile::random: return "random";
    case ConstantProfile::material: return "material";
    case ConstantProfile::material_laser: return "material-laser";
    case ConstantProfile::material_color: return "material-color";
    case ConstantProfile::material_impostor: return "material-impostor";
    case ConstantProfile::material_layers: return "material-layers";
    case ConstantProfile::decals: return "decals";
    case ConstantProfile::particle_techniques: return "particle-techniques";
    case ConstantProfile::voxel_chunk: return "voxel-chunk";
    case ConstantProfile::voxel_materials: return "voxel-materials";
    case ConstantProfile::composition: return "composition";
    case ConstantProfile::composition_fog: return "composition-fog";
    case ConstantProfile::hdr: return "hdr";
    case ConstantProfile::rect: return "rect";
    case ConstantProfile::cluster: return "cluster";
    case ConstantProfile::main_light_cluster: return "main-light-cluster";
    case ConstantProfile::main_light_lights: return "main-light-lights";
    case ConstantProfile::reflection: return "reflection";
    case ConstantProfile::bloom: return "bloom";
    case ConstantProfile::ao: return "ao";
    case ConstantProfile::fsr_easu: return "fsr-easu";
    case ConstantProfile::fsr_rcas: return "fsr-rcas";
    case ConstantProfile::index: return "index";
    case ConstantProfile::auto_hdr: return "auto-hdr";
    case ConstantProfile::godrays: return "godrays";
    case ConstantProfile::cloud: return "cloud";
    case ConstantProfile::cluster_culling: return "cluster-culling";
    case ConstantProfile::hzb: return "hzb";
    case ConstantProfile::volumetric_cluster: return "volumetric-cluster";
    case ConstantProfile::volumetric_lights: return "volumetric-lights";
    case ConstantProfile::volumetric_frame: return "volumetric-frame";
    }
    return "unknown";
}

TextureKind parse_texture_kind(const std::string& kind) {
    if (kind == "2d") return TextureKind::two_d;
    if (kind == "3d") return TextureKind::three_d;
    if (kind == "2darray") return TextureKind::two_d_array;
    if (kind == "cube") return TextureKind::cube;
    if (kind == "cubearray") return TextureKind::cube_array;
    throw std::runtime_error("texture kind must be 2d, 3d, 2darray, cube, or cubearray");
}

const char* texture_kind_name(TextureKind kind) {
    switch (kind) {
    case TextureKind::two_d: return "2d";
    case TextureKind::three_d: return "3d";
    case TextureKind::two_d_array: return "2darray";
    case TextureKind::cube: return "cube";
    case TextureKind::cube_array: return "cubearray";
    }
    return "unknown";
}

uint32_t texture_slices(TextureKind kind) {
    if (kind == TextureKind::cube) return 6;
    if (kind == TextureKind::cube_array) return 12;
    if (kind == TextureKind::two_d_array) return 6;
    if (kind == TextureKind::three_d) return 4;
    return 1;
}

uint32_t texture_slices(const TextureBinding& binding) {
    return binding.slices == 0 ? texture_slices(binding.kind) : binding.slices;
}

TextureBinding parse_texture_binding(const std::string& binding) {
    std::istringstream input(binding);
    std::vector<std::string> fields;
    std::string field;
    while (std::getline(input, field, ':')) fields.push_back(field);
    if (fields.size() < 2 || fields.size() > 5 || binding.back() == ':') {
        throw std::runtime_error("textures must use slot:kind[:mips[:slices[:widthxheight]]]");
    }
    TextureBinding result{
        static_cast<uint32_t>(parse_u64(fields[0])), parse_texture_kind(fields[1]), 1u};
    if (fields.size() >= 3) result.mip_levels = static_cast<uint32_t>(parse_u64(fields[2]));
    if (fields.size() >= 4) result.slices = static_cast<uint32_t>(parse_u64(fields[3]));
    if (fields.size() == 5) {
        const auto split = fields[4].find('x');
        if (split == std::string::npos) throw std::runtime_error("expected widthxheight");
        const auto width = parse_u64(fields[4].substr(0, split));
        const auto height = parse_u64(fields[4].substr(split + 1));
        if (!width || !height || width > 4096 || height > 4096) {
            throw std::runtime_error("expected texture dimensions in 1..4096");
        }
        result.width = static_cast<uint32_t>(width);
        result.height = static_cast<uint32_t>(height);
    }
    return result;
}

std::string texture_sizes_json(const Options& options) {
    std::ostringstream sizes;
    sizes << "[";
    for (size_t i = 0; i < options.textures.size(); ++i) {
        const auto& binding = options.textures[i];
        if (i != 0) sizes << ", ";
        sizes << "[" << binding.width << ", " << binding.height << "]";
    }
    sizes << "]";
    return sizes.str();
}

Options parse_options(int argc, char** argv) {
    Options options;
    for (int index = 1; index < argc; ++index) {
        const std::string name = argv[index];
        auto value = [&]() -> std::string {
            if (++index >= argc) {
                throw std::runtime_error("missing value after " + name);
            }
            return argv[index];
        };
        if (name == "--vertex") {
            options.vertex = std::filesystem::u8path(value());
        } else if (name == "--baseline") {
            options.baseline = std::filesystem::u8path(value());
        } else if (name == "--candidate") {
            options.candidate = std::filesystem::u8path(value());
        } else if (name == "--stage") {
            const std::string stage = value();
            if (stage == "compute") {
                options.stage = ShaderStage::compute;
            } else if (stage == "vertex") {
                options.stage = ShaderStage::vertex;
            } else if (stage != "pixel") {
                throw std::runtime_error("stage must be vertex, pixel or compute");
            }
        } else if (name == "--fixture") {
            options.fixture = value();
        } else if (name == "--failure-dir") {
            options.failure_dir = std::filesystem::u8path(value());
        } else if (name == "--capture-dir") {
            options.capture_dir = std::filesystem::u8path(value());
        } else if (name == "--glass-alpha-word") {
            const auto bits = parse_u64(value());
            if (bits > UINT32_MAX) throw std::runtime_error("expected a 32-bit alpha word");
            options.glass_alpha_word = static_cast<uint32_t>(bits);
        } else if (name == "--glass-buffer-slot") {
            const auto slot = parse_u64(value());
            if (slot >= D3D11_COMMONSHADER_CONSTANT_BUFFER_API_SLOT_COUNT)
                throw std::runtime_error("invalid glass constant buffer slot");
            options.glass_buffer_slot = static_cast<uint32_t>(slot);
        } else if (name == "--width") {
            options.width = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--height") {
            options.height = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--dispatch-width") {
            options.dispatch_width = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--dispatch-height") {
            options.dispatch_height = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--cases") {
            options.cases = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--seed") {
            options.seed = parse_u64(value());
        } else if (name == "--absolute-tolerance") {
            options.absolute_tolerance = parse_double(value());
        } else if (name == "--relative-tolerance") {
            options.relative_tolerance = parse_double(value());
        } else if (name == "--ulp-tolerance") {
            options.ulp_tolerance = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--bitwise") {
            options.bitwise = true;
        } else if (name == "--texture-slot") {
            options.textures = {{
                static_cast<uint32_t>(parse_u64(value())), TextureKind::two_d, 1}};
        } else if (name == "--texture-slots") {
            options.textures.clear();
            std::stringstream slots(value());
            std::string slot;
            while (std::getline(slots, slot, ',')) {
                options.textures.push_back({
                    static_cast<uint32_t>(parse_u64(slot)), TextureKind::two_d, 1});
            }
        } else if (name == "--textures") {
            options.textures.clear();
            std::stringstream bindings(value());
            std::string binding;
            while (std::getline(bindings, binding, ',')) {
                options.textures.push_back(parse_texture_binding(binding));
            }
        } else if (name == "--structured-inputs") {
            options.structured_inputs.clear();
            std::stringstream bindings(value());
            std::string binding;
            while (std::getline(bindings, binding, ',')) {
                const size_t first = binding.find(':');
                const size_t second = binding.find(':', first + 1);
                const size_t third = second == std::string::npos
                    ? std::string::npos
                    : binding.find(':', second + 1);
                if (first == std::string::npos) {
                    throw std::runtime_error(
                        "structured inputs must use slot:elements[:stride]");
                }
                options.structured_inputs.push_back({
                    static_cast<uint32_t>(parse_u64(binding.substr(0, first))),
                    static_cast<uint32_t>(parse_u64(binding.substr(
                        first + 1, second == std::string::npos
                            ? std::string::npos : second - first - 1))),
                    second == std::string::npos ? 4u : static_cast<uint32_t>(
                        parse_u64(binding.substr(
                            second + 1, third == std::string::npos
                                ? std::string::npos : third - second - 1))),
                    parse_structured_input_profile(
                        third == std::string::npos
                            ? "random" : binding.substr(third + 1)),
                });
            }
        } else if (name == "--smooth-texture-slots") {
            options.smooth_texture_slots.clear();
            std::stringstream slots(value());
            std::string slot;
            while (std::getline(slots, slot, ',')) {
                if (!slot.empty()) {
                    options.smooth_texture_slots.push_back(
                        static_cast<uint32_t>(parse_u64(slot)));
                }
            }
        } else if (name == "--monochrome-texture-slots") {
            options.monochrome_texture_slots.clear();
            std::stringstream slots(value());
            std::string slot;
            while (std::getline(slots, slot, ',')) {
                if (!slot.empty()) {
                    options.monochrome_texture_slots.push_back(
                        static_cast<uint32_t>(parse_u64(slot)));
                }
            }
        } else if (name == "--structured-output-elements") {
            options.structured_output_elements =
                static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--structured-output-stride") {
            options.structured_output_stride =
                static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--structured-outputs") {
            options.structured_outputs.clear();
            std::stringstream bindings(value());
            std::string binding;
            while (std::getline(bindings, binding, ',')) {
                const size_t first = binding.find(':');
                const size_t second = binding.find(':', first + 1);
                const size_t third = binding.find(':', second + 1);
                if (first == std::string::npos || second == std::string::npos) {
                    throw std::runtime_error(
                        "structured outputs must use slot:elements:stride[:profile]");
                }
                options.structured_outputs.push_back({
                    static_cast<uint32_t>(parse_u64(binding.substr(0, first))),
                    static_cast<uint32_t>(parse_u64(binding.substr(
                        first + 1, second - first - 1))),
                    static_cast<uint32_t>(parse_u64(binding.substr(
                        second + 1, third == std::string::npos
                            ? std::string::npos : third - second - 1))),
                    third == std::string::npos
                        ? StructuredOutputProfile::zero
                        : parse_structured_output_profile(binding.substr(third + 1)),
                });
            }
        } else if (name == "--sampler-slot") {
            options.samplers.front().slot =
                static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--samplers") {
            options.samplers.clear();
            std::stringstream samplers(value());
            std::string sampler;
            while (std::getline(samplers, sampler, ',')) {
                const size_t separator = sampler.find(':');
                if (separator == std::string::npos) {
                    throw std::runtime_error(
                        "samplers must use slot:point[:comparison] or slot:linear[:comparison]");
                }
                const uint32_t slot = static_cast<uint32_t>(
                    parse_u64(sampler.substr(0, separator)));
                const size_t second = sampler.find(':', separator + 1);
                const std::string filter = sampler.substr(
                    separator + 1, second == std::string::npos
                        ? std::string::npos : second - separator - 1);
                if (filter != "point" && filter != "linear") {
                    throw std::runtime_error(
                        "sampler filter must be point or linear");
                }
                const bool comparison = second != std::string::npos
                    && sampler.substr(second + 1) == "comparison";
                if (second != std::string::npos && !comparison) {
                    throw std::runtime_error(
                        "sampler mode must be comparison");
                }
                options.samplers.push_back({slot, filter == "point", comparison});
            }
        } else if (name == "--constant-buffer-slot") {
            options.constant_buffers.front().slot =
                static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--constant-profile") {
            options.constant_buffers.front().profile =
                parse_constant_profile(value());
        } else if (name == "--constant-buffers") {
            options.constant_buffers.clear();
            std::stringstream bindings(value());
            std::string binding;
            while (std::getline(bindings, binding, ',')) {
                const size_t separator = binding.find(':');
                if (separator == std::string::npos) {
                    throw std::runtime_error(
                        "constant buffers must use slot:profile");
                }
                options.constant_buffers.push_back(
                    {
                        static_cast<uint32_t>(parse_u64(
                            binding.substr(0, separator))),
                        parse_constant_profile(binding.substr(separator + 1)),
                    });
            }
        } else if (name == "--filter") {
            const std::string filter = value();
            if (filter == "point") {
                options.samplers.front().point = true;
            } else if (filter != "linear") {
                throw std::runtime_error("filter must be point or linear");
            } else {
                options.samplers.front().point = false;
            }
        } else if (name == "--output") {
            const std::string output = value();
            if (output == "depth") {
                options.depth_output = true;
                options.output_components = 1;
            } else if (output != "color") {
                throw std::runtime_error("output must be color or depth");
            }
        } else if (name == "--output-components") {
            options.output_components = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--output-targets") {
            options.output_targets = static_cast<uint32_t>(parse_u64(value()));
        } else if (name == "--texture-outputs") {
            options.texture_outputs = parse_u64(value()) != 0;
        } else if (name == "--output-target-components") {
            options.output_target_components.clear();
            std::stringstream components(value());
            std::string component;
            while (std::getline(components, component, ',')) {
                options.output_target_components.push_back(
                    static_cast<uint32_t>(parse_u64(component)));
            }
        } else if (name == "--thread-group") {
            std::stringstream values(value());
            std::string component;
            for (size_t component_index = 0; component_index < 3; ++component_index) {
                if (!std::getline(values, component, ',')) {
                    throw std::runtime_error("thread group must use x,y,z");
                }
                options.thread_group[component_index] =
                    static_cast<uint32_t>(parse_u64(component));
            }
            if (std::getline(values, component, ',')) {
                throw std::runtime_error("thread group must use x,y,z");
            }
        } else if (name == "--game-samplers") {
            options.game_samplers = value();
            if (options.game_samplers.empty()) throw std::runtime_error("missing game filtering setting");
        } else if (name == "--device-info") {
            options.device_info = true;
        } else if (name == "--warp") {
            options.warp = true;
        } else if (name == "--driver-defaults") {
            options.driver_defaults = true;
        } else {
            throw std::runtime_error("unknown argument: " + name);
        }
    }
    if (options.warp && options.driver_defaults) {
        throw std::runtime_error("--driver-defaults only applies to hardware");
    }
    if (options.device_info) return options;
    if (options.glass_alpha_word) {
        if (options.stage != ShaderStage::pixel || options.fixture != "mesh-material"
            || options.cases != 1 || options.capture_dir.empty()
            || std::none_of(options.textures.begin(), options.textures.end(),
                [](const auto& t) { return t.slot == 15 && t.kind == TextureKind::two_d; })
            || std::none_of(options.constant_buffers.begin(), options.constant_buffers.end(),
                [&](const auto& c) {
                    return c.slot == options.glass_buffer_slot && c.profile == ConstantProfile::material;
                })) {
            throw std::runtime_error("glass capture requires a mesh-material pixel case with t15 and CB_GLASS");
        }
    } else if (options.glass_buffer_slot) {
        throw std::runtime_error("--glass-buffer-slot requires --glass-alpha-word");
    } else if (!options.capture_dir.empty() &&
        (options.cases != 1 || options.stage != ShaderStage::compute)) {
        throw std::runtime_error("--capture-dir requires a single compute case");
    }
    if (options.bitwise && (options.absolute_tolerance || options.relative_tolerance ||
                            options.ulp_tolerance)) {
        throw std::runtime_error("--bitwise requires zero numeric tolerances");
    }
    if ((options.stage == ShaderStage::pixel && options.vertex.empty())
        || options.baseline.empty() || options.candidate.empty()) {
        throw std::runtime_error(
            "--baseline and --candidate are required; pixel stage also needs --vertex");
    }
    if (options.width == 0 || options.height == 0 || options.cases == 0) {
        throw std::runtime_error("width, height, and cases must be positive");
    }
    if (options.dispatch_width == 0) options.dispatch_width = options.width;
    if (options.dispatch_height == 0) options.dispatch_height = options.height;
    if (options.output_components == 0 || options.output_components > 4
        || options.output_targets == 0 || options.output_targets > 8
        || std::any_of(
            options.thread_group.begin(), options.thread_group.end(),
            [](uint32_t value) { return value == 0; })) {
        throw std::runtime_error("output components and thread-group sizes must be positive");
    }
    if (options.output_target_components.empty()) {
        options.output_target_components.assign(
            options.output_targets, options.output_components);
    }
    const bool sparse = options.stage == ShaderStage::pixel && !options.depth_output;
    if (options.output_target_components.size() != options.output_targets
        || options.output_target_components.back() == 0
        || std::any_of(
            options.output_target_components.begin(),
            options.output_target_components.end(),
            [sparse](uint32_t value) { return (!sparse && value == 0) || value > 4; })) {
        throw std::runtime_error(
            "expected 1..4 components per output, or 0 for an unused intermediate color slot");
    }
    if (options.stage == ShaderStage::compute && options.depth_output) {
        throw std::runtime_error("compute stage does not support depth output");
    }
    if (options.depth_output && (options.output_targets != 1 || options.output_components != 1
        || options.output_target_components[0] != 1)) {
        throw std::runtime_error("depth output requires one single-channel target");
    }
    if (options.structured_output_elements > 0 && options.structured_outputs.empty()) {
        options.structured_outputs.push_back({
            0, options.structured_output_elements, options.structured_output_stride,
            StructuredOutputProfile::zero});
    }
    if (!options.structured_outputs.empty()
        && (options.stage != ShaderStage::compute || options.output_components != 1)) {
        throw std::runtime_error(
            "structured output requires compute stage and one output component");
    }
    if (options.width > 4096 || options.height > 4096) {
        throw std::runtime_error("texture dimensions must not exceed 4096");
    }
    for (auto& texture : options.textures) {
        if (!texture.width) texture.width = options.width;
        if (!texture.height) texture.height = options.height;
    }
    if (std::any_of(
            options.textures.begin(), options.textures.end(),
            [](const TextureBinding& texture) {
                const uint32_t slices = texture_slices(texture);
                uint32_t size = std::max(texture.width, texture.height);
                if (texture.kind == TextureKind::three_d) size = std::max(size, slices);
                return texture.mip_levels == 0 || texture.mip_levels > 13
                    || size < (1u << (texture.mip_levels - 1))
                    || ((texture.kind == TextureKind::cube || texture.kind == TextureKind::cube_array)
                        && texture.width != texture.height)
                    || slices == 0 || slices > 2048
                    || (texture.kind == TextureKind::two_d && slices != 1)
                    || (texture.kind == TextureKind::cube && slices != 6)
                    || (texture.kind == TextureKind::cube_array
                        && (slices < 6 || slices % 6 != 0));
            })) {
        throw std::runtime_error("invalid texture dimensions, mip count or slice count");
    }
    if (std::any_of(
            options.textures.begin(),
            options.textures.end(),
            [](const TextureBinding& texture) {
                return texture.slot >= D3D11_COMMONSHADER_INPUT_RESOURCE_SLOT_COUNT;
            })
        || std::any_of(
            options.structured_inputs.begin(),
            options.structured_inputs.end(),
            [](const StructuredInputBinding& input) {
                return input.slot >= D3D11_COMMONSHADER_INPUT_RESOURCE_SLOT_COUNT
                    || input.elements == 0 || input.stride == 0
                    || (input.stride & 3) != 0;
            })
        || std::any_of(
            options.structured_outputs.begin(),
            options.structured_outputs.end(),
            [](const StructuredOutputBinding& output) {
                return output.slot >= D3D11_PS_CS_UAV_REGISTER_COUNT
                    || output.elements == 0 || output.stride == 0
                    || (output.stride & 3) != 0;
            })
        || std::any_of(
            options.samplers.begin(),
            options.samplers.end(),
            [](const auto& sampler) {
                return sampler.slot >= D3D11_COMMONSHADER_SAMPLER_SLOT_COUNT;
            })
        || std::any_of(
            options.constant_buffers.begin(),
            options.constant_buffers.end(),
            [](const ConstantBinding& binding) {
                return binding.slot
                    >= D3D11_COMMONSHADER_CONSTANT_BUFFER_API_SLOT_COUNT;
            })) {
        throw std::runtime_error("resource binding slot is out of range");
    }
    if (options.structured_output_stride == 0
        || (options.structured_output_stride & 3) != 0) {
        throw std::runtime_error("structured output stride must be a positive multiple of four");
    }
    if (options.texture_outputs && std::any_of(
            options.structured_outputs.begin(), options.structured_outputs.end(),
            [&options](const StructuredOutputBinding& output) {
                return output.slot < options.output_targets;
            })) {
        throw std::runtime_error(
            "structured output slots must not overlap texture output slots");
    }
    return options;
}

std::string json_escape(const std::string& text) {
    std::ostringstream output;
    for (const unsigned char value : text) {
        switch (value) {
        case '\\': output << "\\\\"; break;
        case '"': output << "\\\""; break;
        case '\n': output << "\\n"; break;
        case '\r': output << "\\r"; break;
        case '\t': output << "\\t"; break;
        default:
            if (value < 0x20) {
                output << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                       << static_cast<unsigned>(value) << std::dec;
            } else {
                output << static_cast<char>(value);
            }
        }
    }
    return output.str();
}

std::string feature_level_name(D3D_FEATURE_LEVEL level) {
    switch (level) {
    case D3D_FEATURE_LEVEL_11_1: return "11_1";
    case D3D_FEATURE_LEVEL_11_0: return "11_0";
    case D3D_FEATURE_LEVEL_10_1: return "10_1";
    case D3D_FEATURE_LEVEL_10_0: return "10_0";
    default: return "unknown";
    }
}

#include "material_fixture.h"
#include "deferred_fixture.h"
#include "indirect_fixture.h"
#include "atmosphere_fixture.h"
#include "volumetric_fixture.h"
#include "comparison.h"
#include "game_samplers.h"
#include "compute_fixture.h"
#include "smaa_fixture.h"

template <typename T>
void write_raw(const std::filesystem::path& path, const std::vector<T>& values);

class Runner {
public:
    explicit Runner(const Options& options) : options_(options) {
        const std::array<D3D_FEATURE_LEVEL, 4> levels = {
            D3D_FEATURE_LEVEL_11_1,
            D3D_FEATURE_LEVEL_11_0,
            D3D_FEATURE_LEVEL_10_1,
            D3D_FEATURE_LEVEL_10_0,
        };
        check(
            D3D11CreateDevice(
                nullptr,
                options.warp ? D3D_DRIVER_TYPE_WARP : D3D_DRIVER_TYPE_HARDWARE,
                nullptr,
                options.device_flags(),
                levels.data(),
                static_cast<UINT>(levels.size()),
                D3D11_SDK_VERSION,
                &device_,
                &feature_level_,
                &context_),
            "D3D11CreateDevice");
        discover_adapter();
        if (uses_game_samplers()) bind_game_samplers(device(), context(), options);
        if (!options.device_info && options.stage != ShaderStage::vertex) create_pipeline();
    }

    ID3D11Device* device() const { return device_.Get(); }
    ID3D11DeviceContext* context() const { return context_.Get(); }
    bool uses_game_samplers() const { return !options_.game_samplers.empty(); }
    const std::string& device_id() const { return device_id_; }
    const std::string& adapter_name() const { return adapter_name_; }
    D3D_FEATURE_LEVEL feature_level() const { return feature_level_; }
    const std::vector<bool>& integer_lanes() const { return integer_lanes_; }

    void update_input(size_t index, const std::vector<float>& values) {
        const TextureBinding& binding = options_.textures.at(index);
        const TextureKind kind = binding.kind;
        const uint32_t mip_levels = binding.mip_levels;
        const bool shadow = is_shadow_map(options_, binding.slot);
        const UINT row_pitch = binding.width * (shadow ? 1 : 4) * sizeof(float);
        const UINT slice_pitch = row_pitch * binding.height;
        if (shadow) {
            std::vector<float> depth(binding.width * binding.height);
            for (uint32_t slice = 0; slice < texture_slices(binding); ++slice) {
                for (size_t i = 0; i < depth.size(); ++i) {
                    depth[i] = values[(slice * depth.size() + i) * 4];
                }
                context_->UpdateSubresource(
                    inputs_.at(index).Get(), D3D11CalcSubresource(0, slice, mip_levels),
                    nullptr, depth.data(), row_pitch, 0);
            }
        } else if (kind == TextureKind::three_d) {
            context_->UpdateSubresource(
                inputs_.at(index).Get(), 0, nullptr, values.data(),
                row_pitch, slice_pitch);
        } else {
            const uint32_t slices = texture_slices(binding);
            for (uint32_t slice = 0; slice < slices; ++slice) {
                context_->UpdateSubresource(
                    inputs_.at(index).Get(),
                    D3D11CalcSubresource(0, slice, mip_levels),
                    nullptr,
                    values.data()
                        + static_cast<size_t>(slice) * binding.width * binding.height * 4,
                    row_pitch,
                    0);
            }
        }
        if (mip_levels > 1) {
            context_->GenerateMips(input_views_.at(index).Get());
        }
    }

    void update_structured_input(
        size_t index, const std::vector<uint32_t>& values) {
        context_->UpdateSubresource(
            structured_inputs_.at(index).Get(),
            0,
            nullptr,
            values.data(),
            0,
            0);
    }

    void update_constants(uint32_t case_index) {
        for (size_t index = 0; index < options_.constant_buffers.size(); ++index) {
            auto constants = constant_values(
                options_.constant_buffers[index], case_index);
            if (options_.glass_alpha_word && options_.constant_buffers[index].slot == options_.glass_buffer_slot) {
                // Force zero on part of the saturated opacity range for both faces.
                constants[0] = constants[1] = -1.0f;
                const auto filename = "cb" + std::to_string(options_.glass_buffer_slot) + ".bin";
                write_raw(options_.capture_dir / filename,
                          std::vector<float>(constants.begin(), constants.end()));
            }
            context_->UpdateSubresource(
                constant_buffers_[index].Get(),
                0,
                nullptr,
                constants.data(),
                0,
                0);
        }
    }

    void initialize_structured_outputs(uint32_t case_index) {
        for (size_t index = 0; index < options_.structured_outputs.size(); ++index) {
            const auto& binding = options_.structured_outputs[index];
            std::vector<uint32_t> values(
                static_cast<size_t>(binding.elements) * binding.stride / 4, 0);
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)
                ^ (static_cast<uint64_t>(binding.slot) << 48)};
            if (binding.profile == StructuredOutputProfile::hdr_feedback) {
                compute_fixture::hdr_feedback(values, random, case_index);
            } else if (compute_fixture::is_cluster_culling(options_) || options_.fixture == "cluster-merge") {
                // Inactive words retain earlier contents. Zeroing them can
                // hide stray stores and missing writes to the header.
                std::fill(values.begin(), values.end(), 0xaaa555aau);
            } else if (options_.fixture == "depth-bounds" && binding.slot == 0) {
                // The last face reads the five extents written by preceding dispatches.
                for (auto& value : values) value = raw_word(0.5f + 20.0f * random.unit());
            } else if (binding.profile == StructuredOutputProfile::hdr_setting) {
                const auto set_float = [&](size_t value, float number) {
                    if (value < values.size()) {
                        std::memcpy(&values[value], &number, sizeof(number));
                    }
                };
                for (size_t value = 0; value < std::min<size_t>(20, values.size()); ++value) {
                    set_float(value, 0.05f + random.unit() * 0.9f);
                }
                set_float(13, 0.8f + random.unit() * 0.4f);
                set_float(18, 0.05f + random.unit() * 0.2f);
                set_float(19, 0.5f + random.unit() * 2.0f);
                for (size_t value = 20; value < std::min<size_t>(28, values.size()); ++value) {
                    set_float(value, 10.0f + random.unit() * 790.0f);
                }
            }
            context_->UpdateSubresource(
                structured_outputs_[index].Get(), 0, nullptr,
                values.data(), 0, 0);
        }
    }

    static constexpr size_t constant_register_count = 4096;

    std::array<float, constant_register_count * 4> constant_values(
        ConstantBinding binding, uint32_t case_index) const {
        const auto profile = binding.profile;
        std::array<float, constant_register_count * 4> constants{};
        if (options_.fixture == "ocean" && binding.slot == 1) {
            compute_fixture::ocean_constants(constants.data(), case_index);
        } else if (profile == ConstantProfile::auto_hdr) {
            const uint32_t dispatch_count = compute_fixture::hdr_dispatches(case_index);
            std::memcpy(&constants[4], &dispatch_count, sizeof(dispatch_count));
        } else if (profile == ConstantProfile::index) {
            constants[0] = 0.0f;
        } else if (profile == ConstantProfile::fsr_easu) {
            const float width = static_cast<float>(options_.width);
            const float height = static_cast<float>(options_.height);
            constants[0] = 1.0f;
            constants[1] = 1.0f;
            constants[2] = 0.0f;
            constants[3] = 0.0f;
            constants[4] = 1.0f / width;
            constants[5] = 1.0f / height;
            constants[6] = 1.0f / width;
            constants[7] = -1.0f / height;
            constants[8] = -1.0f / width;
            constants[9] = 2.0f / height;
            constants[10] = 1.0f / width;
            constants[11] = 2.0f / height;
            constants[12] = 0.0f;
            constants[13] = 4.0f / height;
        } else if (profile == ConstantProfile::fsr_rcas) {
            constants[0] = std::exp2(-0.2f);
        } else if (compute_fixture::is_cluster_culling(options_)) {
            compute_fixture::culling_constants(constants.data(), binding, case_index, options_);
        } else if (options_.fixture == "cluster-merge") {
            compute_fixture::set_uint(constants.data(), 1, 64 - case_index % 19);
            compute_fixture::set_uint(constants.data(), 5, case_index % 5);
        } else if (profile == ConstantProfile::cluster) {
            const uint32_t slice_size = std::min(options_.width, 64u);
            const uint32_t depth_lights = 2;
            std::memcpy(&constants[1], &slice_size, sizeof(slice_size));
            std::memcpy(&constants[5], &depth_lights, sizeof(depth_lights));
        } else if (profile == ConstantProfile::main_light_cluster) {
            const uint32_t one = 1;
            const uint32_t all_bits = 0xffffffffu;
            std::memcpy(&constants[1], &one, sizeof(one));
            std::memcpy(&constants[4], &one, sizeof(one));
            std::memcpy(&constants[7 * 4], &all_bits, sizeof(all_bits));
            constants[3] = 1.0f;
            constants[6 * 4 + 2] = 10000.0f;
            constants[6 * 4 + 3] = 1.0f;
        } else if (profile == ConstantProfile::main_light_lights) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            const auto set_uint = [&](size_t offset, uint32_t value) {
                std::memcpy(&constants[offset], &value, sizeof(value));
            };
            float* ambient = constants.data();
            ambient[0] = random.unit() * 2.0f - 1.0f;
            ambient[1] = random.unit() * 2.0f - 1.0f;
            ambient[2] = -0.5f - random.unit() * 2.0f;
            ambient[3] = 0.2f;
            ambient[4] = 0.2f + random.unit() * 0.8f;
            ambient[5] = 0.2f + random.unit() * 0.8f;
            ambient[6] = 0.2f + random.unit() * 0.8f;
            ambient[7] = 0.5f + random.unit() * 2.0f;

            float* point = constants.data() + 510 * 4;
            point[0] = random.unit() * 2.0f - 1.0f;
            point[1] = random.unit() * 2.0f - 1.0f;
            point[2] = -0.5f - random.unit() * 2.0f;
            point[3] = 0.2f;
            set_uint(510 * 4 + 4, 0xff906000u | (case_index & 1u));
            point[5] = 0.5f + random.unit() * 2.0f;
            point[6] = 4.0f;
            point[7] = 2.0f;

            float* spot = constants.data() + 1020 * 4;
            spot[0] = random.unit() * 2.0f - 1.0f;
            spot[1] = random.unit() * 2.0f - 1.0f;
            spot[2] = -0.5f - random.unit() * 2.0f;
            spot[3] = 0.2f;
            spot[4] = 0.0f;
            spot[5] = 0.0f;
            spot[6] = 1.0f;
            spot[7] = 0.5f + random.unit() * 2.0f;
            // Cookie nibble 1 selects layer zero. This exercises both the
            // ordinary and flow-cookie sampling paths in main_light.
            set_uint(1020 * 4 + 8, 0xff906010u | (case_index & 1u));
            spot[9] = 1.5f;
            spot[10] = -0.25f;
            spot[11] = 4.0f;
            spot[12] = 2.0f;
            for (uint32_t diagonal = 0; diagonal < 4; ++diagonal) {
                spot[16 + diagonal * 5] = 1.0f;
            }
            spot[32] = 0.0f;
            spot[33] = 0.0f;
            spot[34] = 0.5f;
            spot[35] = 0.2f;
            float* cookie = constants.data() + 92 * 4;
            cookie[0] = random.unit() * 0.25f;
            cookie[1] = random.unit() * 0.25f;
            cookie[4] = 0.05f;
            cookie[5] = (case_index & 2u) != 0 ? 0.2f : 0.05f;
            cookie[6] = 0.35f;
        } else if (profile == ConstantProfile::volumetric_cluster
                   || profile == ConstantProfile::volumetric_lights
                   || profile == ConstantProfile::volumetric_frame) {
            set_volumetric_constants(constants.data(), binding, case_index, options_);
        } else if (profile == ConstantProfile::ao) {
            set_ao_settings(constants.data(), case_index, options_);
        } else if (profile == ConstantProfile::color_grade) {
            // CB_PERFRAME. Keep the letterbox below half height so every
            // case reaches the grade, even with PS_BLACK_BARS enabled.
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            constants[7 * 4] = float(case_index) / 60.0f;
            constants[46 * 4 + 3] = float(case_index % 9) / 8.0f; // LUT blend
            constants[48 * 4 + 3] = 0.4f + random.unit() * 1.8f;
            constants[49 * 4] = random.unit() * 0.15f;
            constants[49 * 4 + 1] = 0.8f + random.unit() * 0.7f;
            constants[59 * 4 + 3] = random.unit() * 0.8f - 0.25f; // zoom
            constants[60 * 4] = float(case_index % 5) / 16.0f;
            constants[60 * 4 + 1] = random.unit() * 0.15f; // grain
            constants[60 * 4 + 2] = random.unit();
            constants[60 * 4 + 3] = 0.1f + random.unit() * 0.5f;
            constants[61 * 4] = random.unit();
            constants[61 * 4 + 1] = random.unit() * 2.0f; // channel offset in pixels
            constants[61 * 4 + 2] = random.unit();
            constants[61 * 4 + 3] = random.unit() * 1.5f - 0.75f; // distortion
            for (int i = 0; i < 4; ++i) constants[62 * 4 + i] = random.unit();
        } else if (profile == ConstantProfile::bloom) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            float* bloom = constants.data() + 570 * 4;
            bloom[0] = case_index == 0 ? 0.2f : random.unit() * 0.5f;
            bloom[1] = case_index == 0 ? 0.8f : bloom[0] + random.unit() * 1.5f;
            bloom[2] = case_index == 0 ? 0.1f : random.unit() * 0.5f;
            bloom[3] = case_index == 0 ? 0.8f : 0.05f + random.unit() * 2.0f;
            bloom[4] = case_index == 0 ? 1.0f : random.unit() * 4.0f;
            bloom[5] = case_index == 0 ? 2.0f : random.unit() * 6.0f;
            bloom[6] = case_index == 0 ? 0.01f : 0.0001f + random.unit() * 0.1f;
        } else if (profile == ConstantProfile::reflection) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            for (uint32_t probe = 0; probe < 128; ++probe) {
                float* record = constants.data() + probe * 40;
                for (uint32_t component = 0; component < 40; ++component) {
                    record[component] = random.unit() * 40.0f - 20.0f;
                }
                record[3] = case_index == 0 ? static_cast<float>(probe % 3)
                    : case_index == 1 ? static_cast<float>(3 + probe % 32)
                    : static_cast<float>((probe & 1) ? 3 + probe % 64 : probe % 3);
                record[4] = (probe % 5 == 0 ? 80.0f : 4.0f) + random.unit();
                record[5] = (probe % 7 == 0 ? 70.0f : 5.0f) + random.unit();
                record[6] = (probe % 11 == 0 ? 65.0f : 6.0f) + random.unit();
            }
        } else if (profile == ConstantProfile::rect) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            // Independent origins and extents expose accidental X splats.
            for (size_t axis = 0; axis < 2; ++axis) {
                const auto size = axis == 0 ? options_.width : options_.height;
                const uint32_t origin = case_index == 0 ? 0u : random.next() % size;
                const uint32_t extent = case_index == 0 ? size : case_index == 1 ? 1u
                    : 1u + random.next() % (size - origin);
                constants[axis] = static_cast<float>(origin);
                constants[2 + axis] = static_cast<float>(extent);
            }
        } else if (profile == ConstantProfile::hdr) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            constants[3 * 4 + 3] = case_index == 0
                ? 1.0f
                : 0.5f + random.unit() * 2.0f;
            constants[4 * 4 + 2] = case_index == 0
                ? 0.0f
                : random.unit() * 0.25f;
            constants[4 * 4 + 3] = case_index == 0
                ? 1.0f
                : 0.5f + random.unit() * 1.5f;
            // Cover both ends of the bloom threshold interpolation, and
            // keep the SSGI prepass in the working range on ordinary draws.
            constants[3] = case_index == 0 ? 0.0f : 2.0f * random.unit();
            constants[4 * 4] = case_index % 3 == 2 ? random.unit() : float(case_index % 3);
            constants[5 * 4] = case_index % 5 == 0 ? 0.5f : 40.0f;
            if (options_.fixture == "ssgi-cascade") {
                // cb_hdr.fMaxDepth is c5.x. Ordinary cases stay within the
                // cascade range; the texture fixture supplies explicit far
                // samples every sixteenth case.
                constants[5 * 4 + 0] = 100.0f;
            }
        } else if (profile == ConstantProfile::composition
                   || profile == ConstantProfile::composition_fog) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            if (case_index == 1) {
                constants.fill(1.0f);
            } else if (case_index > 1) {
                for (float& value : constants) value = random.unit();
            }
            for (uint32_t fog = 0; fog < 2; ++fog) {
                float* record = constants.data() + (64 + fog * 7) * 4;
                const bool colored = profile == ConstantProfile::composition_fog;
                for (uint32_t component = 0; component < 4; ++component) {
                    record[component] = colored ? random.unit() : 0.0f;
                    record[4 + component] = colored ? random.unit() : 0.0f;
                    record[12 + component] = colored ? random.unit() : 0.0f;
                    record[16 + component] = colored ? random.unit() : 0.0f;
                }
                record[8] = random.unit() * 20.0f;
                record[9] = 0.001f + random.unit() * 2.0f;
                record[10] = 0.05f + random.unit() * 4.0f;
                record[11] = 0.001f + random.unit() * 2.0f;
                record[20] = 0.001f + random.unit() * 2.0f;
                record[21] = 0.05f + random.unit() * 4.0f;
                record[22] = random.unit() * 20.0f;
                record[23] = 0.001f + random.unit() * 2.0f;
            }
        } else if (profile == ConstantProfile::cluster_culling) {
            const uint32_t first_light = 0;
            const uint32_t one_light = 1;
            std::memcpy(&constants[4], &first_light, sizeof(first_light));
            std::memcpy(&constants[5], &one_light, sizeof(one_light));
            constants[90 * 4 + 0] = 0.0f;
            constants[90 * 4 + 1] = 0.0f;
            constants[90 * 4 + 2] = 0.0f;
            constants[90 * 4 + 3] = 1.0e12f;
        } else if (profile == ConstantProfile::hzb) {
            const uint32_t max_pixel_x = options_.width - 1;
            const uint32_t max_pixel_y = options_.height - 1;
            const uint32_t dispatch_count = case_index + 1;
            std::memcpy(&constants[0], &max_pixel_x, sizeof(max_pixel_x));
            std::memcpy(&constants[1], &max_pixel_y, sizeof(max_pixel_y));
            std::memcpy(&constants[2], &max_pixel_x, sizeof(max_pixel_x));
            std::memcpy(&constants[3], &max_pixel_y, sizeof(max_pixel_y));
            std::memcpy(&constants[4], &dispatch_count, sizeof(dispatch_count));
        } else if (profile == ConstantProfile::cloud) {
            set_sky_frame(constants.data(), case_index, options_);
        } else if (profile == ConstantProfile::godrays) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            const float jitter = random.unit();

            // Directional light in view space and toward the water surface.
            constants[1 * 4 + 0] = 0.1f + 0.2f * jitter;
            constants[1 * 4 + 1] = 0.15f;
            constants[1 * 4 + 2] = 0.95f;
            constants[2 * 4 + 0] = 0.08f;
            constants[2 * 4 + 1] = -0.06f;
            constants[2 * 4 + 2] = case_index % 4 == 3 ? -0.5f : 1.0f;
            constants[3 * 4 + 0] = 0.85f;
            constants[3 * 4 + 1] = 0.72f;
            constants[3 * 4 + 2] = 0.55f;
            constants[3 * 4 + 3] = 0.75f + jitter;
            constants[8 * 4 + 3] = 0.1f + 0.6f * random.unit();

            // Water-plane and caustic controls. Alternating the surface makes
            // the underwater variant enter both accepted and rejected paths.
            constants[11 * 4 + 3] = case_index % 4 == 2 ? -2.0f : 2.0f;
            constants[12 * 4 + 2] = 2.0f + 6.0f * random.unit();
            constants[13 * 4 + 0] = random.unit();
            constants[13 * 4 + 1] = random.unit();

            constants[14 * 4 + 0] = float(options_.width);
            constants[14 * 4 + 1] = float(options_.height);
            constants[14 * 4 + 2] = 1.0f / float(options_.width);
            constants[14 * 4 + 3] = 1.0f / float(options_.height);

            // Cascade 1 maps the camera-centered march into the unit cube.
            // Periodic translation outside the cube explicitly tests reject.
            float* cascade = constants.data() + 19 * 4;
            const float scale = 0.02f + 0.08f * random.unit();
            cascade[0] = scale;
            cascade[5] = scale;
            cascade[10] = scale;
            const float center = case_index % 5 == 4 ? 1.75f : 0.5f;
            cascade[12] = center;
            cascade[13] = center;
            cascade[14] = center;
            cascade[15] = 1.0f;

            constants[45 * 4 + 0] = 0.9f;
            constants[45 * 4 + 1] = 0.78f;
            constants[45 * 4 + 2] = 0.62f;
            constants[45 * 4 + 3] = 0.35f + 0.6f * random.unit();
            constants[46 * 4 + 0] = 0.5f + random.unit();
        } else if (profile == ConstantProfile::random && case_index == 1) {
            constants.fill(1.0f);
        } else if (profile == ConstantProfile::random && case_index > 1) {
            SplitMix64 random{
                options_.seed ^ (static_cast<uint64_t>(case_index) << 32)};
            for (float& value : constants) {
                value = random.unit() * 4.0f - 2.0f;
            }
        } else if (profile == ConstantProfile::projection) {
            for (uint32_t matrix_register = 0; matrix_register <= 44;
                 matrix_register += 4) {
                constants[(matrix_register + 0) * 4 + 0] = 1.0f;
                constants[(matrix_register + 1) * 4 + 1] = 1.0f;
                constants[(matrix_register + 2) * 4 + 2] = 1.0f;
                constants[(matrix_register + 3) * 4 + 3] = 1.0f;
            }
            constants[2 * 4 + 2] = -2.0f;
            constants[3 * 4 + 2] = -1.0f;
            constants[49 * 4 + 2] = 1.0f;
            constants[49 * 4 + 3] = 1.0f;
            constants[49 * 4 + 1] = 500.0f;
            std::memcpy(
                &constants[51 * 4], &options_.width, sizeof(options_.width));
            std::memcpy(
                &constants[51 * 4 + 1],
                &options_.height,
                sizeof(options_.height));
            constants[51 * 4 + 2] = 1.0f / static_cast<float>(options_.width);
            constants[51 * 4 + 3] = 1.0f / static_cast<float>(options_.height);
            constants[52 * 4] = 1.0f / static_cast<float>(options_.width);
            constants[52 * 4 + 1] = 1.0f / static_cast<float>(options_.height);
            constants[52 * 4 + 2] = 1.0f / static_cast<float>(options_.width);
            constants[52 * 4 + 3] = 1.0f / static_cast<float>(options_.height);
            constants[53 * 4] = 1.0f;
            constants[53 * 4 + 1] = 1.0f;
            constants[54 * 4] =
                1.0f - 0.5f / static_cast<float>(options_.width);
            constants[54 * 4 + 1] =
                1.0f - 0.5f / static_cast<float>(options_.height);
            constants[54 * 4 + 2] = constants[54 * 4];
            constants[54 * 4 + 3] = constants[54 * 4 + 1];
            constants[55 * 4] = constants[54 * 4];
            constants[55 * 4 + 1] = constants[54 * 4 + 1];
            constants[56 * 4] = 1.0f;
            constants[56 * 4 + 1] = 1.0f;
            constants[60 * 4] = 1.0f;
            constants[60 * 4 + 1] = 1.0f;
        }
        if (smaa_fixture::enabled(options_) && binding.slot == 0) {
            smaa_fixture::metrics(constants.data(), options_, case_index);
        } else if (options_.fixture == "scaled-copy" && binding.slot == 5) {
            // Cube vertices use the current viewport. Backbuffer copies
            // use the previous one, which can differ along either axis.
            constants[53 * 4]     = 1.0f - 0.125f * float(case_index % 3);
            constants[53 * 4 + 1] = 1.0f - 0.125f * float(case_index % 5);
            constants[56 * 4]     = 1.0f - 0.125f * float(case_index % 4);
            constants[56 * 4 + 1] = 1.0f - 0.125f * float((case_index / 4) % 4);
        } else if (options_.fixture == "scaled-copy" && binding.slot == 12) {
            constants[7 * 4 + 1] = float(case_index % 33) / 32.0f;
        } else if (options_.fixture == "gui-background" && binding.slot == 0) {
            constants[0] = float(options_.width);
            constants[1] = float(options_.height);
            constants[2] = float(case_index % 5) / 4.0f;
            constants[3] = float((case_index / 5) % 5) / 4.0f;
        } else if (options_.fixture == "gui-array" && binding.slot == 0) {
            constants[4] = float(case_index % texture_slices(TextureKind::two_d_array));
        } else if (options_.fixture == "cloud-upsample" && binding.slot == 0) {
            constants[0] = 1.0f - 0.125f * float(case_index % 3);
            constants[1] = 1.0f - 0.125f * float(case_index % 5);
            constants[2] = 1.0f / float(options_.width);
            constants[3] = 1.0f / float(options_.height);
        } else if (options_.fixture == "probe" && binding.slot == 0) {
            // Cube arrays contain two probes. Cycle through point conversion
            // and four progressively wider cones on both layers.
            constants[0] = float((case_index / 5) % 2);
            constants[1] = float(case_index % 5);
        } else if (options_.fixture == "probe" && binding.slot == 12) {
            constants[8 * 4 + 3] = float(case_index % 17) / 16.0f;
        } else if (options_.fixture == "push-map" && binding.slot == 0) {
            constants[0] = case_index % 2 ? 0.0f : -0.125f;
            constants[1] = case_index % 3 ? 0.0f : 0.25f;
            constants[2] = 0.25f;
            constants[3] = 4.0f;
            constants[4] = 0.25f;
        } else if (options_.fixture == "push-map" && binding.slot == 12) {
            constants[7 * 4 + 3] = 1.0f / float(30 + case_index % 120);
        } else if (compute_fixture::is_hzb(options_)) {
            compute_fixture::hzb_constants(constants.data(), binding, case_index, options_);
        } else if (options_.fixture == "depth-bounds") {
            compute_fixture::bounds_constants(constants.data(), binding, case_index);
        } else if (options_.fixture == "auto-hdr" && binding.slot == 9) {
            constants[12] = 0.1f * float(case_index % 5);
            constants[13] = 0.3f;
            constants[14] = 0.8f;
        } else if (is_mesh_material(options_)) {
            set_material_constants(constants.data(), binding, case_index, options_);
        } else if (is_deferred_light(options_)) {
            set_deferred_constants(constants.data(), binding, case_index, options_);
        } else if (is_sky_pass(options_) && binding.slot == 5) {
            set_sky_projection(constants.data(), case_index);
        } else if (options_.fixture == "godrays" && binding.slot == 5) {
            set_shaft_projection(constants.data(), case_index);
        } else if (options_.fixture == "volumetric" && binding.slot == 5) {
            set_volumetric_projection(constants.data(), case_index, options_);
        } else if (options_.fixture == "composition") {
            set_composition_constants(constants.data(), binding, case_index);
        } else if (options_.fixture == "indirect-temporal") {
            set_temporal_constants(constants.data(), binding, case_index);
        } else if (options_.fixture == "indirect-upscale") {
            set_upscale_constants(constants.data(), binding, case_index, options_);
        } else if (is_indirect_light(options_)) {
            set_indirect_constants(constants.data(), binding, case_index, options_);
        }
        return constants;
    }

    using ImagePair = std::pair<std::vector<float>, std::vector<float>>;

    ImagePair render_pair(uint32_t index) {
        if (options_.stage == ShaderStage::compute) {
            // Structured UAVs are writable inputs. Restore the initial state
            // and finish each readback before reusing those resources.
            initialize_structured_outputs(index);
            submit(false, staging_targets_);
            auto baseline = readback(staging_targets_);
            initialize_structured_outputs(index);
            submit(true, staging_targets_);
            return {std::move(baseline), readback(staging_targets_)};
        }
        // Submit both draws and snapshot all attachments before the first
        // blocking Map. Keep the two draws adjacent even for a full G-buffer.
        submit(false, staging_targets_);
        submit(true, candidate_staging_);
        return {readback(staging_targets_), readback(candidate_staging_)};
    }

private:
    using Images = std::vector<ComPtr<ID3D11Texture2D>>;

    void submit(bool candidate, const Images& staging) {
        constexpr float clear[4] = {0.0f, 0.0f, 0.0f, 0.0f};
        if (options_.stage == ShaderStage::compute) {
            for (const auto& view : compute_views_) {
                context_->ClearUnorderedAccessViewFloat(view.Get(), clear);
            }
            std::vector<ID3D11UnorderedAccessView*> views;
            uint32_t count = static_cast<uint32_t>(compute_views_.size());
            if (!options_.structured_outputs.empty()) {
                count = std::max(count, 1 + std::max_element(
                    options_.structured_outputs.begin(),
                    options_.structured_outputs.end(),
                    [](const auto& left, const auto& right) {
                        return left.slot < right.slot;
                    })->slot);
            }
            views.resize(count, nullptr);
            for (size_t index = 0; index < compute_views_.size(); ++index) {
                views[index] = compute_views_[index].Get();
            }
            if (!options_.structured_outputs.empty()) {
                for (size_t index = 0; index < options_.structured_outputs.size(); ++index) {
                    views[options_.structured_outputs[index].slot] =
                        structured_output_views_[index].Get();
                }
            }
            context_->CSSetUnorderedAccessViews(
                0, static_cast<UINT>(views.size()), views.data(), nullptr);
            context_->CSSetShader(
                candidate ? candidate_compute_shader_.Get()
                          : baseline_compute_shader_.Get(),
                nullptr,
                0);
            context_->Dispatch(
                (options_.dispatch_width + options_.thread_group[0] - 1)
                    / options_.thread_group[0],
                (options_.dispatch_height + options_.thread_group[1] - 1)
                    / options_.thread_group[1],
                1);
            std::vector<ID3D11UnorderedAccessView*> no_views(views.size(), nullptr);
            context_->CSSetUnorderedAccessViews(
                0, static_cast<UINT>(no_views.size()), no_views.data(), nullptr);
        } else if (options_.depth_output) {
            context_->ClearDepthStencilView(
                depth_view_.Get(), D3D11_CLEAR_DEPTH, 0.0f, 0);
        } else {
            for (const auto& view : render_target_views_) {
                if (view) context_->ClearRenderTargetView(view.Get(), clear);
            }
        }
        if (options_.stage == ShaderStage::pixel) {
            context_->PSSetShader(
                candidate ? candidate_shader_.Get() : baseline_shader_.Get(),
                nullptr,
                0);
            context_->Draw(3, 0);
        }
        const auto& targets = options_.stage == ShaderStage::compute
            ? compute_targets_ : render_targets_;
        for (size_t i = 0; i < targets.size(); ++i) {
            if (targets[i]) context_->CopyResource(staging[i].Get(), targets[i].Get());
        }
        for (size_t i = 0; i < structured_outputs_.size(); ++i) {
            context_->CopyResource(structured_stagings_[i].Get(), structured_outputs_[i].Get());
        }
    }

    std::vector<float> readback(const Images& staging) {
        std::vector<float> output;
        for (size_t target = 0; target < staging.size(); ++target) {
            if (!staging[target]) continue;
            D3D11_MAPPED_SUBRESOURCE mapped{};
            check(context_->Map(
                staging[target].Get(), 0, D3D11_MAP_READ, 0, &mapped),
                "Map texture output");
            const size_t components =
                options_.output_target_components[target];
            const size_t old_size = output.size();
            output.resize(old_size + static_cast<size_t>(options_.width)
                * options_.height * components);
            const size_t row_size = static_cast<size_t>(options_.width)
                * components * sizeof(float);
            for (uint32_t y = 0; y < options_.height; ++y) {
                if (components == 3) {
                    const float* source = reinterpret_cast<const float*>(
                        static_cast<const uint8_t*>(mapped.pData)
                            + y * mapped.RowPitch);
                    float* destination = output.data() + old_size
                        + static_cast<size_t>(y) * options_.width * 3;
                    for (uint32_t x = 0; x < options_.width; ++x) {
                        std::memcpy(destination + x * 3, source + x * 4,
                            3 * sizeof(float));
                    }
                } else {
                    std::memcpy(
                        reinterpret_cast<uint8_t*>(output.data() + old_size)
                            + y * row_size,
                        static_cast<const uint8_t*>(mapped.pData)
                            + y * mapped.RowPitch,
                        row_size);
                }
            }
            context_->Unmap(staging[target].Get(), 0);
        }
        for (size_t index = 0; index < options_.structured_outputs.size(); ++index) {
            D3D11_MAPPED_SUBRESOURCE mapped{};
            check(context_->Map(
                structured_stagings_[index].Get(), 0, D3D11_MAP_READ, 0, &mapped),
                "Map structured output");
            const auto& binding = options_.structured_outputs[index];
            const size_t value_count = static_cast<size_t>(binding.elements)
                * binding.stride / sizeof(float);
            const size_t old_size = output.size();
            output.resize(old_size + value_count);
            std::memcpy(
                output.data() + old_size, mapped.pData,
                value_count * sizeof(float));
            context_->Unmap(structured_stagings_[index].Get(), 0);
        }
        return output;
    }

    static DXGI_FORMAT output_format(uint32_t components) {
        switch (components) {
        case 1: return DXGI_FORMAT_R32_FLOAT;
        case 2: return DXGI_FORMAT_R32G32_FLOAT;
        // D3D11 does not permit R32G32B32_FLOAT render targets/UAVs. Store an
        // unused alpha channel and compact it during readback.
        case 3: return DXGI_FORMAT_R32G32B32A32_FLOAT;
        case 4: return DXGI_FORMAT_R32G32B32A32_FLOAT;
        default: throw std::runtime_error("invalid output component count");
        }
    }
    void discover_adapter() {
        ComPtr<IDXGIDevice> dxgi_device;
        check(device_.As(&dxgi_device), "query IDXGIDevice");
        ComPtr<IDXGIAdapter> adapter;
        check(dxgi_device->GetAdapter(&adapter), "GetAdapter");
        DXGI_ADAPTER_DESC description{};
        check(adapter->GetDesc(&description), "GetDesc");
        if (options_.device_info) {
            LARGE_INTEGER driver{};
            const HRESULT result = adapter->CheckInterfaceSupport(__uuidof(IDXGIDevice), &driver);
            std::ostringstream identity;
            identity << std::hex << description.VendorId << "-" << description.DeviceId
                     << "-" << description.SubSysId << "-" << description.Revision
                     << "-" << description.AdapterLuid.HighPart << "-" << description.AdapterLuid.LowPart
                     << "-" << (SUCCEEDED(result) ? driver.QuadPart : 0);
            device_id_ = identity.str();
        }
        const int required = WideCharToMultiByte(
            CP_UTF8, 0, description.Description, -1, nullptr, 0, nullptr, nullptr);
        if (required > 1) {
            std::string utf8(static_cast<size_t>(required), '\0');
            WideCharToMultiByte(
                CP_UTF8,
                0,
                description.Description,
                -1,
                utf8.data(),
                required,
                nullptr,
                nullptr);
            utf8.pop_back();
            adapter_name_ = utf8;
        }
    }

    ComPtr<ID3D11Texture2D> create_texture(
        D3D11_USAGE usage,
        UINT bind_flags,
        UINT cpu_flags,
        DXGI_FORMAT format = DXGI_FORMAT_R32G32B32A32_FLOAT) {
        D3D11_TEXTURE2D_DESC description{};
        description.Width = options_.width;
        description.Height = options_.height;
        description.MipLevels = 1;
        description.ArraySize = 1;
        description.Format = format;
        description.SampleDesc.Count = 1;
        description.Usage = usage;
        description.BindFlags = bind_flags;
        description.CPUAccessFlags = cpu_flags;
        ComPtr<ID3D11Texture2D> texture;
        check(device_->CreateTexture2D(&description, nullptr, &texture), "CreateTexture2D");
        return texture;
    }

    ComPtr<ID3D11Resource> create_input_texture(const TextureBinding& binding) {
        const TextureKind kind = binding.kind;
        const UINT bind_flags = D3D11_BIND_SHADER_RESOURCE
            | (binding.mip_levels > 1 ? D3D11_BIND_RENDER_TARGET : 0);
        const UINT generate_mips = binding.mip_levels > 1
            ? D3D11_RESOURCE_MISC_GENERATE_MIPS
            : 0;
        if (kind == TextureKind::three_d) {
            D3D11_TEXTURE3D_DESC description{};
            description.Width = binding.width;
            description.Height = binding.height;
            description.Depth = texture_slices(binding);
            description.MipLevels = binding.mip_levels;
            description.Format = DXGI_FORMAT_R32G32B32A32_FLOAT;
            description.Usage = D3D11_USAGE_DEFAULT;
            description.BindFlags = bind_flags;
            description.MiscFlags = generate_mips;
            ComPtr<ID3D11Texture3D> texture;
            check(device_->CreateTexture3D(&description, nullptr, &texture), "CreateTexture3D");
            ComPtr<ID3D11Resource> resource;
            check(texture.As(&resource), "query Texture3D resource");
            return resource;
        }

        D3D11_TEXTURE2D_DESC description{};
        description.Width = binding.width;
        description.Height = binding.height;
        description.MipLevels = binding.mip_levels;
        description.ArraySize = texture_slices(binding);
        description.Format = is_shadow_map(options_, binding.slot)
            ? DXGI_FORMAT_R32_FLOAT : DXGI_FORMAT_R32G32B32A32_FLOAT;
        description.SampleDesc.Count = 1;
        description.Usage = D3D11_USAGE_DEFAULT;
        description.BindFlags = bind_flags;
        description.MiscFlags = generate_mips;
        if (kind == TextureKind::cube || kind == TextureKind::cube_array) {
            description.MiscFlags |= D3D11_RESOURCE_MISC_TEXTURECUBE;
        }
        ComPtr<ID3D11Texture2D> texture;
        check(device_->CreateTexture2D(&description, nullptr, &texture), "Create input Texture2D");
        ComPtr<ID3D11Resource> resource;
        check(texture.As(&resource), "query Texture2D resource");
        return resource;
    }

    ComPtr<ID3D11Buffer> create_structured_buffer(
        uint32_t elements, uint32_t stride, D3D11_USAGE usage,
        UINT bind_flags, UINT cpu_flags) {
        D3D11_BUFFER_DESC description{};
        description.ByteWidth = elements * stride;
        description.Usage = usage;
        description.BindFlags = bind_flags;
        description.CPUAccessFlags = cpu_flags;
        description.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
        description.StructureByteStride = stride;
        ComPtr<ID3D11Buffer> buffer;
        check(device_->CreateBuffer(&description, nullptr, &buffer), "Create structured buffer");
        return buffer;
    }

    void create_pipeline() {
        const auto baseline = read_binary(options_.baseline);
        const auto candidate = read_binary(options_.candidate);
        if (options_.stage == ShaderStage::compute) {
            integer_lanes_ = compute_integer_lanes(options_, baseline);
            check(
                device_->CreateComputeShader(
                    baseline.data(), baseline.size(), nullptr,
                    &baseline_compute_shader_),
                "CreateComputeShader baseline");
            check(
                device_->CreateComputeShader(
                    candidate.data(), candidate.size(), nullptr,
                    &candidate_compute_shader_),
                "CreateComputeShader candidate");
        } else {
            const auto vertex = read_binary(options_.vertex);
            check(
                device_->CreateVertexShader(
                    vertex.data(), vertex.size(), nullptr, &vertex_shader_),
                "CreateVertexShader");
            check(
                device_->CreatePixelShader(
                    baseline.data(), baseline.size(), nullptr, &baseline_shader_),
                "CreatePixelShader baseline");
            check(
                device_->CreatePixelShader(
                    candidate.data(), candidate.size(), nullptr, &candidate_shader_),
                "CreatePixelShader candidate");
        }

        for (const TextureBinding& binding : options_.textures) {
            inputs_.push_back(create_input_texture(binding));
            ComPtr<ID3D11ShaderResourceView> view;
            check(
                device_->CreateShaderResourceView(
                    inputs_.back().Get(), nullptr, &view),
                "CreateShaderResourceView");
            input_views_.push_back(std::move(view));
        }
        for (const StructuredInputBinding& binding : options_.structured_inputs) {
            structured_inputs_.push_back(create_structured_buffer(
                binding.elements,
                binding.stride,
                D3D11_USAGE_DEFAULT,
                D3D11_BIND_SHADER_RESOURCE,
                0));
            ComPtr<ID3D11ShaderResourceView> view;
            check(
                device_->CreateShaderResourceView(
                    structured_inputs_.back().Get(), nullptr, &view),
                "Create structured ShaderResourceView");
            structured_input_views_.push_back(std::move(view));
        }
        if (options_.stage == ShaderStage::compute) {
            for (const auto& binding : options_.structured_outputs) {
                structured_outputs_.push_back(create_structured_buffer(
                    binding.elements, binding.stride, D3D11_USAGE_DEFAULT,
                    D3D11_BIND_UNORDERED_ACCESS, 0));
                structured_stagings_.push_back(create_structured_buffer(
                    binding.elements, binding.stride, D3D11_USAGE_STAGING,
                    0, D3D11_CPU_ACCESS_READ));
                ComPtr<ID3D11UnorderedAccessView> view;
                check(device_->CreateUnorderedAccessView(
                    structured_outputs_.back().Get(), nullptr, &view),
                    "Create structured UnorderedAccessView");
                structured_output_views_.push_back(std::move(view));
            }
            if (options_.texture_outputs) {
                for (uint32_t index = 0; index < options_.output_targets; ++index) {
                    compute_targets_.push_back(create_texture(
                        D3D11_USAGE_DEFAULT, D3D11_BIND_UNORDERED_ACCESS, 0,
                        output_format(options_.output_target_components[index])));
                    staging_targets_.push_back(create_texture(
                        D3D11_USAGE_STAGING, 0, D3D11_CPU_ACCESS_READ,
                        output_format(options_.output_target_components[index])));
                    ComPtr<ID3D11UnorderedAccessView> view;
                    check(device_->CreateUnorderedAccessView(
                        compute_targets_.back().Get(), nullptr, &view),
                        "CreateUnorderedAccessView");
                    compute_views_.push_back(std::move(view));
                }
            }
        } else if (options_.depth_output) {
            render_targets_.push_back(create_texture(
                D3D11_USAGE_DEFAULT, D3D11_BIND_DEPTH_STENCIL, 0, DXGI_FORMAT_D32_FLOAT));
            check(
                device_->CreateDepthStencilView(
                    render_targets_.back().Get(), nullptr, &depth_view_),
                "CreateDepthStencilView");
        } else {
            for (uint32_t index = 0; index < options_.output_targets; ++index) {
                // A normal-only decal can write SV_Target1 with no target 0.
                // Keep the null view in the slot and omit it from readback.
                if (!options_.output_target_components[index]) {
                    render_targets_.emplace_back();
                    render_target_views_.emplace_back();
                    continue;
                }
                render_targets_.push_back(create_texture(
                    D3D11_USAGE_DEFAULT, D3D11_BIND_RENDER_TARGET, 0,
                    output_format(options_.output_target_components[index])));
                ComPtr<ID3D11RenderTargetView> view;
                check(device_->CreateRenderTargetView(
                    render_targets_.back().Get(), nullptr, &view),
                    "CreateRenderTargetView");
                render_target_views_.push_back(std::move(view));
            }
        }

        for (size_t index = 0; index < render_targets_.size(); ++index) {
            if (!render_targets_[index]) {
                staging_targets_.emplace_back();
                candidate_staging_.emplace_back();
                continue;
            }
            const auto format = options_.depth_output ? DXGI_FORMAT_D32_FLOAT
                : output_format(options_.output_target_components[index]);
            for (auto* images : {&staging_targets_, &candidate_staging_}) {
                images->push_back(create_texture(D3D11_USAGE_STAGING, 0, D3D11_CPU_ACCESS_READ, format));
            }
        }

        D3D11_BUFFER_DESC buffer_description{};
        buffer_description.ByteWidth = constant_register_count * 16;
        buffer_description.Usage = D3D11_USAGE_DEFAULT;
        buffer_description.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        for (const ConstantBinding& binding : options_.constant_buffers) {
            const auto constants = constant_values(binding, 0);
            D3D11_SUBRESOURCE_DATA buffer_data{};
            buffer_data.pSysMem = constants.data();
            ComPtr<ID3D11Buffer> buffer;
            check(
                device_->CreateBuffer(
                    &buffer_description, &buffer_data, &buffer),
                "CreateBuffer");
            constant_buffers_.push_back(std::move(buffer));
        }

        if (!uses_game_samplers()) create_fixture_samplers();
        bind_pipeline();
    }

    void create_fixture_samplers() {
        for (const SamplerBinding& binding : options_.samplers) {
            D3D11_SAMPLER_DESC sampler_description{};
            sampler_description.Filter = binding.comparison
                ? (binding.point
                    ? D3D11_FILTER_COMPARISON_MIN_MAG_MIP_POINT
                    : D3D11_FILTER_COMPARISON_MIN_MAG_MIP_LINEAR)
                : (binding.point
                    ? D3D11_FILTER_MIN_MAG_MIP_POINT
                    : D3D11_FILTER_MIN_MAG_MIP_LINEAR);
            sampler_description.AddressU = D3D11_TEXTURE_ADDRESS_CLAMP;
            sampler_description.AddressV = D3D11_TEXTURE_ADDRESS_CLAMP;
            sampler_description.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
            if (options_.fixture == "probe" && (binding.slot == 2 || binding.slot == 11)) {
                sampler_description.AddressU = D3D11_TEXTURE_ADDRESS_MIRROR;
                sampler_description.AddressV = D3D11_TEXTURE_ADDRESS_MIRROR;
            } else if (options_.fixture == "volumetric" && binding.slot == 3) {
                sampler_description.AddressU = D3D11_TEXTURE_ADDRESS_WRAP;
                sampler_description.AddressV = D3D11_TEXTURE_ADDRESS_WRAP;
                sampler_description.AddressW = D3D11_TEXTURE_ADDRESS_WRAP;
            } else if (is_mesh_material(options_) || is_deferred_light(options_)
                       || is_sky_pass(options_) || options_.fixture == "godrays"
                       || options_.fixture == "composition" || is_indirect_light(options_)
                       || options_.fixture == "scaled-copy") {
                if (binding.slot == 0 || binding.slot == 3 || binding.slot == 4) {
                    sampler_description.AddressU = D3D11_TEXTURE_ADDRESS_WRAP;
                    if (binding.slot != 4) {
                        sampler_description.AddressV = D3D11_TEXTURE_ADDRESS_WRAP;
                    }
                } else if (binding.slot == 11) {
                    sampler_description.AddressU = D3D11_TEXTURE_ADDRESS_MIRROR;
                    sampler_description.AddressV = D3D11_TEXTURE_ADDRESS_MIRROR;
                }
            }
            sampler_description.MaxLOD = D3D11_FLOAT32_MAX;
            sampler_description.ComparisonFunc = D3D11_COMPARISON_LESS_EQUAL;
            ComPtr<ID3D11SamplerState> sampler;
            check(
                device_->CreateSamplerState(&sampler_description, &sampler),
                "CreateSamplerState");
            samplers_.push_back(std::move(sampler));
        }
    }

    void bind_pipeline() {
        D3D11_RASTERIZER_DESC rasterizer_description{};
        rasterizer_description.FillMode = D3D11_FILL_SOLID;
        rasterizer_description.CullMode = D3D11_CULL_NONE;
        rasterizer_description.DepthClipEnable = TRUE;
        check(
            device_->CreateRasterizerState(
                &rasterizer_description, &rasterizer_state_),
            "CreateRasterizerState");

        if (options_.depth_output) {
            D3D11_DEPTH_STENCIL_DESC depth_description{};
            depth_description.DepthEnable = TRUE;
            depth_description.DepthWriteMask = D3D11_DEPTH_WRITE_MASK_ALL;
            depth_description.DepthFunc = D3D11_COMPARISON_ALWAYS;
            check(
                device_->CreateDepthStencilState(
                    &depth_description, &depth_state_),
                "CreateDepthStencilState");
        }

        D3D11_VIEWPORT viewport{};
        viewport.Width = static_cast<float>(options_.width);
        viewport.Height = static_cast<float>(options_.height);
        viewport.MaxDepth = 1.0f;
        if (options_.stage == ShaderStage::pixel) {
            context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            context_->VSSetShader(vertex_shader_.Get(), nullptr, 0);
        }
        for (size_t index = 0; index < options_.constant_buffers.size(); ++index) {
            ID3D11Buffer* constant_buffer = constant_buffers_[index].Get();
            context_->VSSetConstantBuffers(
                options_.constant_buffers[index].slot, 1, &constant_buffer);
            context_->PSSetConstantBuffers(
                options_.constant_buffers[index].slot, 1, &constant_buffer);
            context_->CSSetConstantBuffers(
                options_.constant_buffers[index].slot, 1, &constant_buffer);
        }
        for (size_t index = 0; index < options_.textures.size(); ++index) {
            ID3D11ShaderResourceView* input_view = input_views_[index].Get();
            context_->PSSetShaderResources(
                options_.textures[index].slot, 1, &input_view);
            context_->CSSetShaderResources(
                options_.textures[index].slot, 1, &input_view);
        }
        for (size_t index = 0; index < options_.structured_inputs.size(); ++index) {
            ID3D11ShaderResourceView* input_view =
                structured_input_views_[index].Get();
            context_->PSSetShaderResources(
                options_.structured_inputs[index].slot, 1, &input_view);
            context_->CSSetShaderResources(
                options_.structured_inputs[index].slot, 1, &input_view);
        }
        for (size_t index = 0; index < samplers_.size(); ++index) {
            ID3D11SamplerState* sampler = samplers_[index].Get();
            context_->PSSetSamplers(
                options_.samplers[index].slot, 1, &sampler);
            context_->CSSetSamplers(
                options_.samplers[index].slot, 1, &sampler);
        }
        if (options_.stage == ShaderStage::compute) {
            return;
        }
        context_->RSSetState(rasterizer_state_.Get());
        context_->RSSetViewports(1, &viewport);
        if (options_.depth_output) {
            context_->OMSetDepthStencilState(depth_state_.Get(), 0);
            context_->OMSetRenderTargets(0, nullptr, depth_view_.Get());
        } else {
            std::vector<ID3D11RenderTargetView*> targets;
            for (const auto& target : render_target_views_) targets.push_back(target.Get());
            context_->OMSetRenderTargets(
                static_cast<UINT>(targets.size()), targets.data(), nullptr);
        }
    }

    const Options& options_;
    std::vector<bool> integer_lanes_;
    ComPtr<ID3D11Device> device_;
    ComPtr<ID3D11DeviceContext> context_;
    D3D_FEATURE_LEVEL feature_level_{};
    std::string adapter_name_;
    std::string device_id_;
    ComPtr<ID3D11VertexShader> vertex_shader_;
    ComPtr<ID3D11PixelShader> baseline_shader_;
    ComPtr<ID3D11PixelShader> candidate_shader_;
    ComPtr<ID3D11ComputeShader> baseline_compute_shader_;
    ComPtr<ID3D11ComputeShader> candidate_compute_shader_;
    std::vector<ComPtr<ID3D11Resource>> inputs_;
    std::vector<ComPtr<ID3D11Buffer>> structured_inputs_;
    std::vector<ComPtr<ID3D11Texture2D>> render_targets_;
    std::vector<ComPtr<ID3D11Texture2D>> compute_targets_;
    std::vector<ComPtr<ID3D11Buffer>> structured_outputs_;
    std::vector<ComPtr<ID3D11Buffer>> structured_stagings_;
    Images staging_targets_, candidate_staging_;
    std::vector<ComPtr<ID3D11ShaderResourceView>> input_views_;
    std::vector<ComPtr<ID3D11ShaderResourceView>> structured_input_views_;
    std::vector<ComPtr<ID3D11RenderTargetView>> render_target_views_;
    ComPtr<ID3D11DepthStencilView> depth_view_;
    std::vector<ComPtr<ID3D11UnorderedAccessView>> structured_output_views_;
    std::vector<ComPtr<ID3D11UnorderedAccessView>> compute_views_;
    std::vector<ComPtr<ID3D11Buffer>> constant_buffers_;
    std::vector<ComPtr<ID3D11SamplerState>> samplers_;
    ComPtr<ID3D11RasterizerState> rasterizer_state_;
    ComPtr<ID3D11DepthStencilState> depth_state_;
};

std::string fill_case(
    std::vector<float>& pixels,
    uint32_t case_index,
    uint32_t width,
    uint32_t height,
    SplitMix64& random) {
    const auto write = [&](uint32_t x, uint32_t y, float r, float g, float b, float a) {
        const size_t offset = (static_cast<size_t>(y) * width + x) * 4;
        pixels[offset] = r;
        pixels[offset + 1] = g;
        pixels[offset + 2] = b;
        pixels[offset + 3] = a;
    };
    const uint32_t pattern = case_index < 8 ? case_index : 8 + (case_index % 3);
    for (uint32_t y = 0; y < height; ++y) {
        for (uint32_t x = 0; x < width; ++x) {
            float r = 0.0f;
            float g = 0.0f;
            float b = 0.0f;
            float a = 1.0f;
            switch (pattern) {
            case 0:
                r = g = b = 0.0f;
                break;
            case 1:
                r = g = b = 1.0f;
                a = 0.25f;
                break;
            case 2:
                r = g = b = x < width / 2 ? 0.0f : 1.0f;
                break;
            case 3:
                r = g = b = y < height / 2 ? 0.0f : 1.0f;
                break;
            case 4:
                r = g = b = x > y ? 1.0f : 0.0f;
                break;
            case 5:
                r = g = b = ((x ^ y) & 1u) ? 1.0f : 0.0f;
                break;
            case 6:
                r = g = b = (x == width / 2 && y == height / 2) ? 1.0f : 0.0f;
                break;
            case 7:
                r = static_cast<float>(x) / static_cast<float>(std::max(1u, width - 1));
                g = static_cast<float>(y) / static_cast<float>(std::max(1u, height - 1));
                b = 1.0f - r;
                a = g;
                break;
            case 8:
                r = random.unit();
                g = random.unit();
                b = random.unit();
                a = random.unit();
                break;
            case 9:
                r = random.unit() * 20.0f - 4.0f;
                g = random.unit() * 20.0f - 4.0f;
                b = random.unit() * 20.0f - 4.0f;
                a = random.unit() * 4.0f;
                break;
            default:
                r = static_cast<float>(x) / static_cast<float>(std::max(1u, width - 1));
                g = static_cast<float>(y) / static_cast<float>(std::max(1u, height - 1));
                b = 0.5f * (r + g);
                r += (random.unit() - 0.5f) * 0.02f;
                g += (random.unit() - 0.5f) * 0.02f;
                b += (random.unit() - 0.5f) * 0.02f;
                a = random.unit();
                break;
            }
            write(x, y, r, g, b, a);
        }
    }
    static const std::array<const char*, 11> names = {
        "black",
        "white",
        "vertical_edge",
        "horizontal_edge",
        "diagonal_edge",
        "checkerboard",
        "single_pixel",
        "gradient",
        "random_unit",
        "random_hdr",
        "noisy_gradient",
    };
    return names[pattern];
}

std::string fill_smooth_case(
    std::vector<float>& pixels,
    uint32_t case_index,
    uint32_t width,
    uint32_t height,
    uint32_t slices) {
    const float phase = static_cast<float>(case_index % 17u) / 16.0f;
    for (uint32_t slice = 0; slice < slices; ++slice) {
        const float z = static_cast<float>(slice)
            / static_cast<float>(std::max(1u, slices - 1));
        for (uint32_t y = 0; y < height; ++y) {
            const float v = static_cast<float>(y)
                / static_cast<float>(std::max(1u, height - 1));
            for (uint32_t x = 0; x < width; ++x) {
                const float u = static_cast<float>(x)
                    / static_cast<float>(std::max(1u, width - 1));
                const size_t offset = (
                    (static_cast<size_t>(slice) * height + y) * width + x) * 4;
                pixels[offset] = 0.75f * u + 0.25f * phase;
                pixels[offset + 1] = 0.75f * v + 0.25f * (1.0f - phase);
                pixels[offset + 2] = 0.5f * (u + v) + 0.25f * z;
                pixels[offset + 3] = 0.5f + 0.25f * phase;
            }
        }
    }
    return "smooth_gradient";
}

template <typename T>
void write_raw(const std::filesystem::path& path, const std::vector<T>& values) {
    std::ofstream stream(path, std::ios::binary);
    if (!stream) {
        throw std::runtime_error("cannot create failure artifact: " + path.string());
    }
    stream.write(
        reinterpret_cast<const char*>(values.data()),
        static_cast<std::streamsize>(values.size() * sizeof(T)));
    stream.close();
    if (!stream) throw std::runtime_error("could not write readback: " + path.string());
}

void preserve_failure(
    const Options& options,
    uint32_t case_index,
    const std::string& pattern,
    const std::vector<std::vector<float>>& inputs,
    const std::vector<float>& baseline,
    const std::vector<float>& candidate,
    const Comparison& comparison,
    const std::string& replay) {
    if (options.failure_dir.empty()) {
        return;
    }
    std::filesystem::create_directories(options.failure_dir);
    for (size_t index = 0; index < inputs.size(); ++index) {
        write_raw(
            options.failure_dir
                / ("input" + std::to_string(index) + ".rgba32f"),
            inputs[index]);
    }
    const char* output_name = options.depth_output ? "depth.r32f" : "color.rgba32f";
    write_raw(options.failure_dir / ("baseline." + std::string(output_name)), baseline);
    write_raw(options.failure_dir / ("candidate." + std::string(output_name)), candidate);
    if (options.stage == ShaderStage::pixel) {
        std::filesystem::copy_file(
            options.vertex,
            options.failure_dir / "vertex.dxbc",
            std::filesystem::copy_options::overwrite_existing);
    }
    std::filesystem::copy_file(
        options.baseline,
        options.failure_dir / "baseline.dxbc",
        std::filesystem::copy_options::overwrite_existing);
    std::filesystem::copy_file(
        options.candidate,
        options.failure_dir / "candidate.dxbc",
        std::filesystem::copy_options::overwrite_existing);
    std::ofstream report(options.failure_dir / "failure.json");
    report << std::setprecision(17)
           << "{\n"
           << "  \"case_index\": " << case_index << ",\n"
           << "  \"pattern\": \"" << json_escape(pattern) << "\",\n"
           << "  \"seed\": " << options.seed << ",\n"
           << "  \"width\": " << options.width << ",\n"
           << "  \"height\": " << options.height << ",\n"
           << "  \"texture_sizes\": " << texture_sizes_json(options) << ",\n"
           << "  \"absolute_tolerance\": " << options.absolute_tolerance << ",\n"
           << "  \"relative_tolerance\": " << options.relative_tolerance << ",\n"
           << "  \"ulp_tolerance\": " << options.ulp_tolerance << ",\n"
           << "  \"output\": \""
           << (options.depth_output ? "depth" : "color") << "\",\n"
           << "  \"replay\": " << replay << ",\n";
    write_comparison(report, options, comparison, comparison);
    report << "\n}\n";
}

#include "vertex_stream.h"

} // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parse_options(argc, argv);
        Runner runner(options);
        if (options.device_info) {
            std::cout << "{\"id\":\"" << runner.device_id()
                      << "\",\"adapter\":\"" << json_escape(runner.adapter_name())
                      << "\",\"flags\":" << options.device_flags()
                      << ",\"level\":" << runner.feature_level();
            write_game_samplers(std::cout, runner.context(), options);
            std::cout << "}\n";
            return 0;
        }
        if (options.stage == ShaderStage::vertex) return run_vertex_cases(options, runner);
        if (!options.capture_dir.empty() && !std::filesystem::create_directory(options.capture_dir)) {
            throw std::runtime_error("capture directory already exists");
        }
        SplitMix64 random{options.seed};
        std::vector<std::vector<float>> inputs(
            options.textures.size());
        for (size_t index = 0; index < inputs.size(); ++index) {
            const auto& binding = options.textures[index];
            inputs[index].resize(
                static_cast<size_t>(binding.width) * binding.height * 4 * texture_slices(binding));
        }
        std::vector<std::vector<uint32_t>> structured_inputs;
        for (const StructuredInputBinding& binding : options.structured_inputs) {
            structured_inputs.emplace_back(
                static_cast<size_t>(binding.elements) * binding.stride / 4);
        }
        ComparisonStats total;
        uint32_t tested_cases = 0;
        bool passed = true;
        std::string failed_pattern;
        uint32_t failed_case = 0;
        Comparison failure;
        std::string replay;
        const bool volumetric_fixture = std::any_of(
            options.constant_buffers.begin(),
            options.constant_buffers.end(),
            [](const ConstantBinding& binding) {
                return binding.profile == ConstantProfile::volumetric_cluster;
            });

        for (uint32_t index = 0; index < options.cases; ++index) {
            std::string pattern;
            for (size_t resource = 0; resource < inputs.size(); ++resource) {
                const auto& texture = options.textures[resource];
                if (smaa_fixture::enabled(options)) {
                    pattern = options.fixture;
                    smaa_fixture::texture(inputs[resource], options, index, texture, random);
                    runner.update_input(resource, inputs[resource]);
                    continue;
                }
                if (compute_fixture::is_hzb(options)) {
                    pattern = options.fixture;
                    compute_fixture::hzb_texture(inputs[resource], index, texture, random, options);
                    runner.update_input(resource, inputs[resource]);
                    continue;
                }
                if (options.fixture == "depth-bounds") {
                    pattern = options.fixture;
                    compute_fixture::bounds_depth(inputs[resource], index, texture);
                    runner.update_input(resource, inputs[resource]);
                    continue;
                }
                if (is_indirect_light(options)) {
                    pattern = options.fixture;
                    fill_indirect_texture(inputs[resource], index, texture, random);
                    runner.update_input(resource, inputs[resource]);
                    continue;
                }
                const bool smooth = std::find(
                    options.smooth_texture_slots.begin(),
                    options.smooth_texture_slots.end(),
                    texture.slot)
                    != options.smooth_texture_slots.end();
                const std::string resource_pattern = smooth
                    ? fill_smooth_case(
                        inputs[resource], is_mesh_material(options)
                            ? index + texture.slot * 3 : index,
                        texture.width, texture.height,
                        texture_slices(texture))
                    : fill_case(
                        inputs[resource],
                        index + static_cast<uint32_t>(resource * 3),
                        texture.width,
                        texture.height * texture_slices(texture),
                        random);
                if (resource == 0) {
                    pattern = resource_pattern;
                }
                if (is_mesh_material(options)) {
                    pattern = "material";
                    fill_material_texture(
                        inputs[resource], index, texture.slot, random, options);
                } else if (is_deferred_light(options)) {
                    pattern = options.fixture;
                    fill_deferred_texture(
                        inputs[resource], index, texture, options.fixture, random);
                } else if (options.fixture == "clouds") {
                    pattern = options.fixture;
                    fill_cloud_texture(inputs[resource], index, texture.slot);
                } else if (options.fixture == "godrays") {
                    pattern = options.fixture;
                    fill_shaft_texture(inputs[resource], index, texture);
                } else if (options.fixture == "composition") {
                    pattern = options.fixture;
                    fill_composition_texture(
                        inputs[resource], index, texture);
                } else if (options.fixture == "ssgi-denoise") {
                    pattern = options.fixture;
                    fill_denoise_texture(inputs[resource], index, texture);
                } else if (options.fixture == "indirect-temporal") {
                    pattern = options.fixture;
                    fill_temporal_texture(inputs[resource], index, texture);
                } else if (options.fixture == "indirect-upscale") {
                    pattern = options.fixture;
                    fill_upscale_texture(
                        inputs[resource], index, texture, random);
                }
                if (volumetric_fixture) {
                    pattern = "volumetric";
                    fill_volumetric_texture(
                        inputs[resource], index, texture);
                }
                if (options.fixture == "ssgi-cascade" && index % 16u == 15u) {
                    const uint32_t slot = texture.slot;
                    const size_t depth_component = slot == 2 ? 0u : 1u;
                    if (slot == 0 || slot == 2 || slot == 3) {
                        for (size_t component = 0;
                             component < inputs[resource].size(); component += 4) {
                            inputs[resource][component + depth_component] =
                                slot == 2 ? 1024.0f : 16.0f;
                        }
                    }
                }
                const bool monochrome = std::find(
                    options.monochrome_texture_slots.begin(),
                    options.monochrome_texture_slots.end(),
                    texture.slot)
                    != options.monochrome_texture_slots.end();
                if (monochrome) {
                    for (size_t component = 0; component < inputs[resource].size();
                         component += 4) {
                        inputs[resource][component + 1] = inputs[resource][component];
                        inputs[resource][component + 2] = inputs[resource][component];
                        inputs[resource][component + 3] = inputs[resource][component];
                    }
                }
                if (options.glass_alpha_word && texture.slot == 15) {
                    // Copy exact source bits, including signed zero and subnormals.
                    auto& pixels = inputs[resource];
                    for (size_t i = 3; i < pixels.size(); i += 4) {
                        std::memcpy(&pixels[i], &*options.glass_alpha_word, sizeof(float));
                    }
                    write_raw(options.capture_dir / "t15.bin", pixels);
                }
                runner.update_input(resource, inputs[resource]);
            }
            for (size_t resource = 0; resource < structured_inputs.size(); ++resource) {
                auto& values = structured_inputs[resource];
                const auto profile = options.structured_inputs[resource].profile;
                if (options.fixture == "cluster-merge") {
                    compute_fixture::merge_clusters(values, random, index);
                } else if (profile == StructuredInputProfile::zero) {
                    std::fill(values.begin(), values.end(), 0u);
                } else if (profile == StructuredInputProfile::volumetric) {
                    fill_volumetric_grid(values, index, options);
                } else if (profile == StructuredInputProfile::main_light && compute_fixture::is_hzb(options)) {
                    compute_fixture::hzb_clusters(values, index);
                } else if (profile == StructuredInputProfile::main_light && is_indirect_light(options)) {
                    fill_indirect_clusters(values, index);
                } else if (profile == StructuredInputProfile::main_light) {
                    std::fill(values.begin(), values.end(), 0u);
                    if (values.size() < 33) {
                        throw std::runtime_error(
                            "main-light structured input needs 33 uint elements");
                    }
                    switch (index % 8) {
                    case 1: values[0] = 0x000001u; values[1] = 0x1u; break;
                    case 2: values[0] = 0x000100u; values[9] = 0x1u; break;
                    case 3: values[0] = 0x010000u; values[17] = 0x1u; break;
                    case 4:
                        values[0] = 0x000101u;
                        values[1] = 0x1u;
                        values[9] = 0x1u;
                        break;
                    case 5:
                        values[0] = 0x010100u;
                        values[9] = 0x1u;
                        values[17] = 0x1u;
                        break;
                    case 6:
                    case 7:
                        values[0] = 0x010101u;
                        values[1] = 0x1u;
                        values[9] = 0x1u;
                        values[17] = 0x1u;
                        break;
                    default: break;
                    }
                    if (is_mesh_material(options)) {
                        add_material_lights(values, index);
                    } else if (is_deferred_light(options)) {
                        fill_deferred_clusters(values, index);
                    }
                } else if (index == 0) {
                    std::fill(values.begin(), values.end(), 0u);
                } else if (index == 1) {
                    if (options.structured_inputs[resource].stride == 32) {
                        std::fill(values.begin(), values.end(), 0u);
                        for (size_t element = 0;
                             element < options.structured_inputs[resource].elements;
                             ++element) {
                            float* bounds = reinterpret_cast<float*>(
                                values.data() + element * 8);
                            bounds[0] = bounds[1] = bounds[2] = -1.0f;
                            bounds[4] = bounds[5] = bounds[6] = 1.0f;
                        }
                    } else {
                        std::fill(values.begin(), values.end(), 1u);
                    }
                } else {
                    if (options.structured_inputs[resource].stride == 32) {
                        for (size_t element = 0;
                             element < options.structured_inputs[resource].elements;
                             ++element) {
                            float* bounds = reinterpret_cast<float*>(
                                values.data() + element * 8);
                            for (uint32_t axis = 0; axis < 3; ++axis) {
                                const float center = random.unit() * 40.0f - 20.0f;
                                const float extent = 0.1f + random.unit() * 80.0f;
                                bounds[axis] = center - extent;
                                bounds[4 + axis] = center + extent;
                            }
                            bounds[3] = bounds[7] = 0.0f;
                        }
                    } else {
                        for (uint32_t& value : values) {
                            value = static_cast<uint32_t>(random.next());
                        }
                    }
                }
                runner.update_structured_input(resource, values);
            }
            runner.update_constants(index);
            const auto [baseline, candidate] = runner.render_pair(index);
            if (!options.capture_dir.empty()) {
                write_raw(options.capture_dir / "baseline.bin", baseline);
                write_raw(options.capture_dir / "candidate.bin", candidate);
            }
            const Comparison comparison = compare_outputs(
                baseline, candidate, options, runner.integer_lanes());
            ++tested_cases;
            total.include(comparison);
            if (!comparison.passed) {
                passed = false;
                failed_pattern = pattern;
                failed_case = index;
                failure = comparison;
                const auto [again_baseline, again_candidate] = runner.render_pair(index);
                replay = replay_report(
                    options, baseline, candidate, again_baseline, again_candidate,
                    runner.integer_lanes());
                preserve_failure(
                    options,
                    index,
                    pattern,
                    inputs,
                    baseline,
                    candidate,
                    comparison,
                    replay);
                break;
            }
        }

        std::cout << std::setprecision(17)
                  << "{\n"
                  << "  \"passed\": " << (passed ? "true" : "false") << ",\n"
                  << "  \"adapter\": \"" << json_escape(runner.adapter_name()) << "\",\n"
                  << "  \"driver\": \"" << (options.warp ? "warp" : "hardware") << "\",\n"
                  << "  \"device_flags\": " << options.device_flags();
        write_game_samplers(std::cout, runner.context(), options);
        std::cout << ",\n"
                  << "  \"feature_level\": \""
                  << feature_level_name(runner.feature_level()) << "\",\n"
                  << "  \"stage\": \""
                  << (options.stage == ShaderStage::compute ? "compute" : "pixel")
                  << "\",\n"
                  << "  \"seed\": " << options.seed << ",\n"
                  << "  \"requested_cases\": " << options.cases << ",\n"
                  << "  \"tested_cases\": " << tested_cases << ",\n"
                  << "  \"width\": " << options.width << ",\n"
                  << "  \"height\": " << options.height << ",\n"
                  << "  \"dispatch_width\": " << options.dispatch_width << ",\n"
                  << "  \"dispatch_height\": " << options.dispatch_height << ",\n"
                  << "  \"absolute_tolerance\": " << options.absolute_tolerance << ",\n"
                  << "  \"relative_tolerance\": " << options.relative_tolerance << ",\n"
                  << "  \"ulp_tolerance\": " << options.ulp_tolerance << ",\n"
                  << "  \"texture_slots\": [";
        for (size_t index = 0; index < options.textures.size(); ++index) {
            if (index != 0) {
                std::cout << ", ";
            }
            std::cout << options.textures[index].slot;
        }
        std::cout << "],\n"
                  << "  \"smooth_texture_slots\": [";
        for (size_t index = 0; index < options.smooth_texture_slots.size(); ++index) {
            if (index != 0) std::cout << ", ";
            std::cout << options.smooth_texture_slots[index];
        }
        std::cout << "],\n"
                  << "  \"texture_kinds\": [";
        for (size_t index = 0; index < options.textures.size(); ++index) {
            if (index != 0) {
                std::cout << ", ";
            }
            std::cout << "\"" << texture_kind_name(options.textures[index].kind)
                      << "\"";
        }
        std::cout << "],\n"
                  << "  \"texture_mips\": [";
        for (size_t index = 0; index < options.textures.size(); ++index) {
            if (index != 0) {
                std::cout << ", ";
            }
            std::cout << options.textures[index].mip_levels;
        }
        std::cout << "],\n"
                  << "  \"texture_sizes\": " << texture_sizes_json(options) << ",\n"
                  << "  \"samplers\": [";
        for (size_t index = 0; index < options.samplers.size(); ++index) {
            if (index != 0) {
                std::cout << ", ";
            }
            std::cout << "{\"slot\": " << options.samplers[index].slot
                      << ", \"filter\": \""
                      << (options.samplers[index].point ? "point" : "linear")
                      << "\", \"comparison\": "
                      << (options.samplers[index].comparison ? "true" : "false")
                      << "}";
        }
        std::cout << "],\n"
                  << "  \"constant_buffers\": [";
        for (size_t index = 0; index < options.constant_buffers.size(); ++index) {
            if (index != 0) {
                std::cout << ", ";
            }
            std::cout << "{\"slot\": " << options.constant_buffers[index].slot
                      << ", \"profile\": \""
                      << constant_profile_name(
                            options.constant_buffers[index].profile)
                      << "\"}";
        }
        std::cout << "],\n"
                  << "  \"output\": \""
                  << (options.depth_output ? "depth" : "color") << "\",\n"
                  << "  \"output_components\": " << options.output_components << ",\n"
                  << "  \"output_targets\": " << options.output_targets << ",\n"
                  << "  \"structured_output_elements\": "
                  << options.structured_output_elements << ",\n"
                  << "  \"structured_output_stride\": "
                  << options.structured_output_stride << ",\n";
        write_comparison(std::cout, options, total, failure);
        if (!passed) {
            const auto location = locate_output(options, failure.worst_index);
            std::cout << ",\n"
                      << "  \"failed_case\": " << failed_case << ",\n"
                      << "  \"failed_pattern\": \""
                      << json_escape(failed_pattern) << "\",\n"
                      << "  \"worst_output\": \"" << location.label << "\",\n"
                      << "  \"worst_element\": " << location.element << ",\n"
                      << "  \"replay\": " << replay;
        }
        std::cout << "\n}\n";
        return passed ? 0 : 2;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << '\n';
        return 1;
    }
}
