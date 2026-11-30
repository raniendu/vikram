"""Functions that agent specs may grant by name."""


def count_words(text: str) -> int:
    """Count whitespace-separated words in the supplied text."""
    return len(text.split())


FUNCTION_TOOLS = {"count_words": count_words}
DELEGATE_TOOL = "delegate_task"
