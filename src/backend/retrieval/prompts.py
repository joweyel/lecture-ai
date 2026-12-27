import argparse
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent

# Every key a prompt file must define. A tuple because `lru_cache` hashes it
REQUIRED_KEYS: tuple[str, ...] = (
    "system",
    "clarify",
    "rewrite",
    "title",
    "agent",
    "sufficiency",
)


@lru_cache
def get_prompts(
    required: tuple[str, ...] = REQUIRED_KEYS,
) -> dict[str, Any]:
    """Load the prompt file named by `PROMPTS_FILE`, cached for the process.

    A relative path resolves against the backend root, so the same value works
    from the container, from a test and from `python -m`.

    Parameters
    ----------
    required : tuple[str, ...], default `REQUIRED_KEYS`
        The keys that must be present and non-empty in the loaded file.

    Returns
    -------
    dict[str, Any]
        The file as it was written, one entry per top-level key.

    Raises
    ------
    ValueError
        If any required key is missing or empty.
    """
    from config import settings

    path = Path(settings.PROMPTS_FILE)
    if not path.is_absolute():
        path = BACKEND_ROOT / path

    prompts: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key in required:
        if not prompts.get(key):
            raise ValueError(f"{path}: needs a non-empty '{key}'")

    logger.info(f"get_prompts: {path}, keys {sorted(prompts)}")
    return prompts


def system_prompt(variant: str) -> str:
    """Look up one system prompt by variant name.

    Parameters
    ----------
    variant : str
        The variant name, one of `variants()`.

    Returns
    -------
    str
        The prompt text.

    Raises
    ------
    KeyError
        If the loaded file has no such variant. A route should check
        `variants()` first and return 422 rather than let this reach the user.
    """
    return get_prompts()["system"][variant]


def clarify_prompt() -> str:
    """The instruction that restates a follow-up as a standalone question.

    Returns
    -------
    str
        The prompt text.
    """
    return get_prompts()["clarify"]


def rewrite_prompt() -> str:
    """The instruction that turns a question into a search query.

    Returns
    -------
    str
        The prompt text.
    """
    return get_prompts()["rewrite"]


def title_prompt() -> str:
    """The instruction that names a conversation from its first question.

    Returns
    -------
    str
        The prompt text.
    """
    return get_prompts()["title"]


def agent_prompt() -> str:
    """The system prompt for the agentic mode, which holds a search tool.

    Returns
    -------
    str
        The prompt text.
    """
    return get_prompts()["agent"]


def sufficiency_prompt() -> str:
    """The system prompt for the gate that runs before generation.

    Returns
    -------
    str
        The prompt text.
    """
    return get_prompts()["sufficiency"]


def variants() -> list[str]:
    """List the variant names `prompt_variant` may be set to.

    Returns
    -------
    list[str]
        The keys of `system` in the loaded file, sorted.
    """
    return sorted(get_prompts()["system"])


def main() -> None:
    """Print the loaded prompt file, to check what a `PROMPTS_FILE` resolves to."""
    # Dummy DATABASE_URL to satisfy config validation when testing this module
    os.environ.setdefault("DATABASE_URL", "unused")
    from config import settings

    parser = argparse.ArgumentParser(description="Show the loaded prompts.")
    parser.add_argument(
        "variant",
        nargs="?",
        help="Print this system prompt in full. Omitted, lists what is loaded",
    )
    args = parser.parse_args()

    if args.variant:
        if args.variant not in variants():
            parser.error(f"no such variant: {args.variant}. Available: {variants()}")
        print(system_prompt(args.variant))
        return

    print(f"file     : {settings.PROMPTS_FILE}")
    print(f"variants : {variants()}")
    for name in variants():
        first = system_prompt(name).split("\n", 1)[0]
        print(f"  {name:<12} {first[:60]}...")
    print(f"rewrite  : {rewrite_prompt().split(chr(10), 1)[0][:60]}...")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
