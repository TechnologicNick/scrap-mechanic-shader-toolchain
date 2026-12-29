"""Check whether the post_volumetric fixtures reach each annotated path."""

from shader_toolchain.coverage_probes import check_canaries


if __name__ == "__main__":
    raise SystemExit(check_canaries("post_volumetric"))
