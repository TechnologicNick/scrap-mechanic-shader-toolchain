// Inputs at each boundary of the edge, weight and neighborhood passes.
namespace smaa_fixture {

bool enabled(const Options& options) {
    return options.fixture == "smaa-edges" || options.fixture == "smaa-weights"
        || options.fixture == "smaa-blend";
}

void metrics(float* data, const Options& options, uint32_t index) {
    data[0] = 1.0f / float(options.width);
    data[1] = 1.0f / float(options.height);
    data[2] = float(options.width);
    data[3] = float(options.height);
    for (uint32_t lane = 0; lane < 4; ++lane) {
        data[4 + lane] = index % 8 == 0 ? 0.0f : float((index + 2 * lane) % 7);
    }
}

void weights(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture) {
    // Synthetic lookup values let us distinguish changes of coordinate, axis,
    // subsample and channel without requiring the original game textures.
    for (uint32_t y = 0; y < texture.height; ++y) {
        for (uint32_t x = 0; x < texture.width; ++x) {
            auto* p = pixels.data() + (size_t(y) * texture.width + x) * 4;
            if (texture.slot == 1) {
                p[0] = float((7 * x + 17 * y + index) % 127) / 255.0f;
                p[1] = float((23 * x + 3 * y + index) % 127) / 255.0f;
            } else if (texture.slot == 2) {
                p[0] = float((x + 2 * y + index) % 3) * (127.0f / 255.0f);
                p[1] = 0.0f;
            } else {
                // In the edge texture red is west and green is north. Long
                // unbroken runs reach the preset-dependent search limits.
                const uint32_t u = x + index / 4;
                const uint32_t v = y + index / 13;
                const bool diagonal = (u + v) % 17 == 0;
                switch (index % 5) {
                case 0:
                    p[0] = 0.0f;
                    p[1] = float(v % 7 == 0 && x > 2 && x + 3 < texture.width);
                    break;
                case 1:
                    p[0] = float(u % 7 == 0 && y > 2 && y + 3 < texture.height);
                    p[1] = 0.0f;
                    break;
                case 2:
                    p[0] = float(u % 19 == 0);
                    p[1] = float(v % 13 == 0);
                    break;
                case 3:
                    p[0] = p[1] = float(diagonal);
                    break;
                default:
                    p[0] = float((u + 17 - v % 17) % 17 == 0);
                    p[1] = float((u + 18 - v % 17) % 17 == 0 || diagonal);
                    break;
                }
            }
            p[2] = p[3] = 0.0f;
        }
    }
}

void texture(std::vector<float>& pixels, const Options& options, uint32_t index,
             const TextureBinding& texture, SplitMix64& random) {
    if (options.fixture == "smaa-weights") {
        weights(pixels, index, texture);
        return;
    }
    const float contrast = index % 4 == 0 ? 0.7f : 0.025f * float(1 + index % 17);
    for (uint32_t y = 0; y < texture.height; ++y) {
        for (uint32_t x = 0; x < texture.width; ++x) {
            auto* p = pixels.data() + (size_t(y) * texture.width + x) * 4;
            const bool edge = ((x + index) / 8 + (y + index / 2) / 11) % 2 != 0;
            if (options.fixture == "smaa-edges") {
                if (texture.slot == 0) {
                    p[0] = 0.1f + contrast * float(edge);
                    p[1] = 0.2f + contrast * float((x + y) % 17 == 0);
                    p[2] = 0.05f * random.unit();
                } else {
                    // Depth discontinuities on both sides of the predicate threshold.
                    p[0] = 0.1f + float(edge) * (index % 3 ? 0.01f : 0.0001f);
                    p[1] = p[2] = 0.0f;
                }
                p[3] = 1.0f;
            } else if (texture.slot == 0) {
                for (uint32_t i = 0; i < 4; ++i) p[i] = random.unit();
            } else {
                for (uint32_t i = 0; i < 4; ++i) {
                    p[i] = edge && (i / 2 == index % 2) ? 0.5f * random.unit() : 0.0f;
                }
            }
        }
    }
}

} // namespace smaa_fixture
