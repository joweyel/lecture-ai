import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_openai import ChatOpenAI
from langsmith import traceable

from config import settings
from ingestion.language import detect_language
from models.enums import Lang
from retrieval.prompts import sufficiency_prompt, system_prompt
from retrieval.rag import RetrievedChunk, cite_position
from schemas.chat import CitedAnswer, Sufficiency

logger = logging.getLogger(__name__)

# `Lang` holds the ISO code, and "Reply in de" asks more of the model than
# "Reply in German" does
LANGUAGE_NAMES: dict[Lang, str] = {Lang.DE: "German", Lang.EN: "English"}

# What `refusal` returns. A fixed string, so the gate's decision reaches the
# user in the same words every time
REFUSALS: dict[Lang, str] = {
    Lang.DE: "Dazu steht nichts im Material.",
    Lang.EN: "There is nothing about that in the material.",
}


def language_note(question: str) -> str:
    """Name the question's language, to be appended to the question.

    Every system prompt already asks for the language of the question, and the
    16 December runs show that holding for four answers of five. Detecting it
    with `lingua` and stating it outright leaves the model nothing to infer.

    Parameters
    ----------
    question : str
        The question as the user typed it.

    Returns
    -------
    str
        A note to append, or an empty string when `lingua` could not decide,
        which leaves the prompt's own instruction in charge.
    """
    language: Lang | None = detect_language(question)
    if language not in LANGUAGE_NAMES:
        logger.info(f"language_note: undecided for {question[:40]!r}")
        return ""
    return (
        f"\n\n[Reply in {LANGUAGE_NAMES[language]}. Keep code, identifiers, "
        "document titles and the [S1] labels as they are.]"
    )


def refusal(question: str) -> str:
    """The text returned when the gate finds the chunks insufficient.

    Written here rather than asked of the model, so the wording cannot be
    argued with. `lingua` picks the language, falling back to English.

    Parameters
    ----------
    question : str
        The question as the user typed it.

    Returns
    -------
    str
        One sentence, in the question's language where it was detected.
    """
    return REFUSALS.get(detect_language(question) or Lang.EN, REFUSALS[Lang.EN])


# `\f`, `\t` and the rest are JSON escapes, so a model that writes `\frac`
# with one backslash loses it when the structured output is parsed, leaving a
# form feed in front of `rac`. `\n` is absent on purpose: a real line break
# cannot be told apart from a mangled `\nabla`
MANGLED: dict[str, str] = {
    "\x0c": "f",  # \frac, \forall
    "\x08": "b",  # \big, \beta
    "\x0b": "v",  # \vec
    "\t": "t",  # \text, \times, \theta
    "\r": "r",  # \rho, \rightarrow
}


def repair_escapes(text: str) -> str:
    """Put back the backslashes a JSON parse turned into control characters.

    Only a control character directly before a letter is repaired, so a tab
    used for layout survives while `\\times` is restored.

    Parameters
    ----------
    text : str
        The answer as parsed.

    Returns
    -------
    str
        The same text with LaTeX commands intact.
    """
    for control, letter in MANGLED.items():
        text = re.sub(f"{re.escape(control)}(?=[a-zA-Z])", f"\\\\{letter}", text)
    return text


@lru_cache
def get_chat_model(
    model: str | None = None,
    temperature: float | None = None,
) -> BaseChatModel:
    """Build a chat model, cached per argument.

    Both arguments are part of the cache key, so a second temperature builds
    its own client instead of reusing the first one.

    The provider follows the model name: anything starting `claude` is
    Anthropic, everything else OpenAI. A Claude model ignores `temperature`,
    which its API no longer accepts.

    Parameters
    ----------
    model : str | None
        Which model to build. None falls back to `CHAT_MODEL`.
    temperature : float | None
        How the model samples. None falls back to `CHAT_TEMPERATURE`.

    Returns
    -------
    BaseChatModel
        The requested chat model.
    """
    name: str = model or settings.CHAT_MODEL
    # `is None`, not `or`: 0.0 is falsy and is the value we use most
    if temperature is None:
        temperature = settings.CHAT_TEMPERATURE
    if name.startswith("claude"):
        # Claude 5 rejects `temperature` outright, 0.0 included, so it is left
        # off and the model samples at its own default. `model_name` and
        # `api_key` are the aliases ChatAnthropic declares
        logger.info(f"get_chat_model: building {name}, temperature not accepted")
        return ChatAnthropic(
            model_name=name,
            api_key=settings.ANTHROPIC_API_KEY,
        )
    logger.info(f"get_chat_model: building {name} at temperature {temperature}")
    return ChatOpenAI(
        model=name,
        temperature=temperature,
        api_key=settings.OPENAI_API_KEY,
    )


def build_context(chunks: Sequence[RetrievedChunk], start: int = 1) -> str:
    """Render retrieved chunks as numbered sources for the prompt.

    Parameters
    ----------
    chunks : Sequence[RetrievedChunk]
        The retrieved chunks, best first.
    start : int, default 1
        Which number to label from. The agent passes how many sources it has
        already handed out, so a second search does not reuse `[S1]`.

    Returns
    -------
    str
        One block per chunk, labelled `[S1]`, `[S2]` and so on. The label is
        positional and only valid for the request that built it.
    """
    blocks: list[str] = []
    for position, chunk in enumerate(chunks, start=start):
        where: str = cite_position(chunk.pages, chunk.locator)
        blocks.append(f"[S{position}] {chunk.document_title}, {where}\n{chunk.content}")
    return "\n\n".join(blocks)


@dataclass(frozen=True, slots=True)
class GateRun:
    """The gate's verdict and what asking for it cost.

    Attributes
    ----------
    verdict : Sufficiency
        Whether the sources support an answer, and the reason.
    input_tokens : int | None
        Prompt tokens the judge consumed. None when no call was made.
    output_tokens : int | None
        Tokens the judge produced. None when no call was made.
    """

    verdict: Sufficiency
    input_tokens: int | None
    output_tokens: int | None

    def as_row(self) -> dict[str, Any]:
        """Flatten this run into the `chat_answers.gate` column.

        Returns
        -------
        dict[str, Any]
            The verdict, its reason, and both token counts.
        """
        return {
            "sufficient": self.verdict.sufficient,
            "reason": self.verdict.reason,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }


@traceable
async def is_sufficient(
    question: str,
    chunks: Sequence[RetrievedChunk],
    model: str | None = None,
    temperature: float | None = None,
    history: list[tuple[str, str]] | None = None,
) -> GateRun:
    """Decide whether the retrieved chunks support an answer.

    Runs between retrieval and generation, and takes the same inputs
    `generate` does, so both judge the same thing. The chunks go through
    `build_context`, which is what the answerer sees.

    Parameters
    ----------
    question : str
        The question, as the user asked it.
    chunks : Sequence[RetrievedChunk]
        The retrieved chunks, best first.
    model : str | None
        Which chat model judges. None falls back to `CHAT_MODEL`.
    temperature : float | None
        How it samples. None falls back to `CHAT_TEMPERATURE`.
    history : list[tuple[str, str]] | None
        Earlier `(question, answer)` pairs, oldest first. Needed because a
        follow-up like "and how does that differ?" names its subject only in
        the turn before it.

    Returns
    -------
    GateRun
        The verdict, its reason, and the tokens the judge used. Empty chunks
        return False without a model call, and so without token counts.
    """
    if not chunks:
        return GateRun(
            verdict=Sufficiency(reason="Nothing was retrieved.", sufficient=False),
            input_tokens=None,
            output_tokens=None,
        )

    messages: list[BaseMessage] = [SystemMessage(sufficiency_prompt())]
    # Without their sources, matching `generate`: re-sending those chunks would
    # grow the prompt by `top_k` blocks per exchange
    for previous_question, previous_answer in history or []:
        messages += [HumanMessage(previous_question), AIMessage(previous_answer)]
    messages.append(
        HumanMessage(f"Sources:\n\n{build_context(chunks)}\n\nQuestion: {question}")
    )
    # `include_raw`, as in `generate`: without it the call returns only the
    # verdict, and the gate's own token counts are lost
    # `json_schema`, not the default forced tool call: both providers have a
    # structured output feature of their own, and a Claude model fills a
    # schema wrongly under the tool call, writing a later field into an
    # earlier field's string
    judge = get_chat_model(model, temperature).with_structured_output(
        Sufficiency, include_raw=True, method="json_schema"
    )
    result: dict[str, Any] = await judge.ainvoke(messages)
    raw: AIMessage = result["raw"]
    verdict: Sufficiency | None = result["parsed"]
    if verdict is None:
        # Schema rejected. Refuse rather than answer, since nothing judged it
        logger.warning(f"is_sufficient: schema rejected, {result['parsing_error']}")
        verdict = Sufficiency(reason="The verdict could not be read.", sufficient=False)
    usage: dict[str, int] = raw.usage_metadata or {}
    logger.info(
        f"is_sufficient: {verdict.sufficient} over {len(chunks)} chunks, "
        f"{verdict.reason}"
    )
    return GateRun(
        verdict=verdict,
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
    )


@traceable
async def generate(
    question: str,
    chunks: Sequence[RetrievedChunk],
    prompt_variant: str = "permissive",
    model: str | None = None,
    temperature: float | None = None,
    history: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Answer a question from the retrieved chunks.

    Parameters
    ----------
    question : str
        The question, in the language of the material.
    chunks : Sequence[RetrievedChunk]
        The retrieved chunks. Empty runs without retrieval, which is the
        baseline rather than a failure.
    prompt_variant : str, default "permissive"
        Which system prompt to use, one of `variants()`.
    model : str | None
        Which chat model answers. None falls back to `CHAT_MODEL`.
    temperature : float | None
        How it samples. None falls back to `CHAT_TEMPERATURE`.
    history : list[tuple[str, str]] | None
        Earlier `(question, answer)` pairs of this conversation, oldest first.
        None or empty is the first question of a conversation, and makes this
        identical to a call with no conversation at all.

    Returns
    -------
    dict[str, Any]
        `parsed` is the `CitedAnswer`, holding the answer text with its inline
        `[S1]` labels and the source numbers it used. `raw` is the `AIMessage`,
        carrying the token counts in `usage_metadata` and the model snapshot in
        `response_metadata`. `parsing_error` is set when the model returned
        something the schema rejected, in which case `parsed` is None.

    Raises
    ------
    KeyError
        If the loaded prompt file has no such variant.
    """
    context: str = build_context(chunks) or "No sources were retrieved."
    messages: list[BaseMessage] = [SystemMessage(system_prompt(prompt_variant))]
    # the earlier pairs go in without their sources: re-sending those chunks
    # would grow the prompt by `top_k` blocks for every exchange
    for previous_question, previous_answer in history or []:
        messages += [HumanMessage(previous_question), AIMessage(previous_answer)]
    messages.append(
        HumanMessage(
            f"Sources:\n\n{context}\n\nQuestion: {question}{language_note(question)}"
        )
    )
    # `include_raw`: without it the call returns only the parsed object, and
    # the token counts and the model snapshot live on the raw message
    # `json_schema`, as in `is_sufficient`: the same mechanism on both
    # providers, so the model block compares models and not tool protocols
    structured = get_chat_model(model, temperature).with_structured_output(
        CitedAnswer, include_raw=True, method="json_schema"
    )
    return await structured.ainvoke(messages)
