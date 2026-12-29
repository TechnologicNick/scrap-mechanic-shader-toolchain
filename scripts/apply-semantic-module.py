"""Regenerate semantic modules and any consumers of their changed shared headers."""

from __future__ import annotations

import argparse
from pathlib import Path

from shader_toolchain.recipes.refresh import refresh_recipes
from shader_toolchain.reconstruct import ToolchainError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("module", nargs="+")
    parser.add_argument(
        "--revalidate-all", action="store_true",
        help="compile and trace even unchanged variants of the refreshed modules",
    )
    parser.add_argument(
        "--replace-edits", action="store_true",
        help="overwrite local semantic edits to the explicitly selected modules",
    )
    args = parser.parse_args()
    try:
        results = refresh_recipes(
            args.corpus, args.module, replace_edits=args.replace_edits,
            revalidate_all=args.revalidate_all,
        )
    except ToolchainError as error:
        parser.error(str(error))
    for result in results:
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
