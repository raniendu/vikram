"""Measure each candidate with the same single model request and grader."""

from pydantic_ai.direct import model_request
from pydantic_ai.messages import ModelRequest
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import EqualsExpected

SETTINGS = ModelSettings(temperature=0, max_tokens=512)
suite = Dataset[str, str, None](
    name="model-answers-v1",
    cases=[
        Case(
            name="extract-reference",
            inputs="Order AX-17 ships Monday. Order BZ-42 ships Tuesday. "
            "Return only the ID of the order shipping Tuesday.",
            expected_output="BZ-42",
        ),
        Case(
            name="apply-two-constraints",
            inputs="Choose the largest even number below 20 from 9, 14, 18, 20, 25. "
            "Return only the number.",
            expected_output="18",
        ),
    ],
    evaluators=[EqualsExpected()],
)


async def answer(prompt: str, *, model: Model) -> str:
    response = await model_request(
        model, [ModelRequest.user_text_prompt(prompt)], model_settings=SETTINGS
    )
    if response.state != "complete" or response.finish_reason in {"length", "error"}:
        raise RuntimeError(
            f"Incomplete model response ({response.state}, {response.finish_reason})"
        )
    return (response.text or "").strip()
