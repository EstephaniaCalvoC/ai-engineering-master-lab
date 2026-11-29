import argparse
from functools import lru_cache
from pathlib import Path

from app.schemas.refinement_prompt import RefinementPrompt

PROMPTS_DIR = Path(__file__).parent

# Version used by the refinement chat. Evals can load any other version with load_refinement_prompt().
# The reply must start with the STATUS line (D10); app/services/refinement.py relies on it.
ACTIVE_REFINEMENT_PROMPT_VERSION = "1.0.0"


# Cached: each version file is read once per process, up to 16 versions. The result is frozen,
# so callers share it safely.
@lru_cache(maxsize=16)
def load_refinement_prompt(version: str) -> RefinementPrompt:
    """Read app/context/refinement/refinement_<version>.json, e.g. 1.0.0 -> refinement_1_0_0.json."""
    path = PROMPTS_DIR / f"refinement_{version.replace('.', '_')}.json"
    return RefinementPrompt.model_validate_json(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Print a versioned refinement system prompt to inspect its text."
    )
    parser.add_argument(
        "version",
        nargs="?",
        default=ACTIVE_REFINEMENT_PROMPT_VERSION,
        help=f"Prompt version to print (default: {ACTIVE_REFINEMENT_PROMPT_VERSION}).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Optional file path to write the prompt (e.g. refinement.md).",
    )
    args = parser.parse_args()
    prompt_text = load_refinement_prompt(args.version).template
    if args.output:
        args.output.write_text(prompt_text, encoding="utf-8")
    else:
        print(prompt_text)
