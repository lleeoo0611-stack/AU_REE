"""Shared types for the v3.1 configuration descriptors."""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, StringConstraints

Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
Text = Annotated[str, StringConstraints(pattern=r"\S")]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Versioned(StrictModel):
    version: Literal["3.1"]


def _only_bool(value: object) -> bool:
    # Literal equality alone can confuse True/False with 1/0.
    if type(value) is not bool:
        raise ValueError("expected a boolean")
    return value


Enabled = Annotated[Literal[True], BeforeValidator(_only_bool)]
Disabled = Annotated[Literal[False], BeforeValidator(_only_bool)]
