from pydantic import BaseModel, ConfigDict, Field


class RefinementPrompt(BaseModel):
    """Versioned system prompt for the refinement chat. It has no examples."""

    # Frozen, so the cached prompt cannot be changed in place
    model_config = ConfigDict(frozen=True)

    version: str = Field(
        pattern=r"^\d+\.\d+\.\d+$",
        description="Semantic version, such as 1.0.0. The file name is derived from it.",
    )
    template: str = Field(
        min_length=1, description="System prompt text, sent as is to the model"
    )
