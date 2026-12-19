from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, Template

from app.schemas.estimation import DetailLevel, EstimationRequest
from app.services.sessions import ProjectMetadata

PROMPTS_DIR = Path(__file__).parent / "estimation"

# Version used for live estimates. A folder is never edited once released: a change is a new
# folder.
ACTIVE_PROMPT_VERSION = "v1"


@lru_cache(maxsize=16)
def _load(version: str) -> tuple[Template, Template]:
    """Compile the templates of one version. Raises if the version or a file is missing."""
    folder = PROMPTS_DIR / version
    if not folder.is_dir():
        raise FileNotFoundError(f"Prompt version not found: {folder}")
    env = Environment(
        loader=FileSystemLoader(folder),
        # A variable the template uses but the code did not pass is an error, not ""
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        # The output is a prompt, not HTML: escaping would change the user's text
        autoescape=False,
        keep_trailing_newline=False,
    )
    return env.get_template("system.j2"), env.get_template("user.j2")


def check_prompt_version(version: str = ACTIVE_PROMPT_VERSION) -> None:
    """Load a version, to fail at startup instead of on the first request."""
    _load(version)


def render_estimation_prompt(
    request: EstimationRequest,
    version: str = ACTIVE_PROMPT_VERSION,
    detail_level: DetailLevel = DetailLevel.DETAILED,
    project_metadata: ProjectMetadata | None = None,
) -> tuple[str, str]:
    """Return the (system, user) prompts for a request.

    `detail_level` is always detailed in production (D11): the model is asked for the
    most detailed output, and the user's level only shapes the narrative built in code.
    The parameter exists so the other branches of the template can be tested.

    `project_metadata` fills the `<project_metadata>` block of v2 and later. Without it the
    block is empty. v1 has no such block and ignores it.
    """
    system, user = _load(version)
    return (
        system.render(
            detail_level=detail_level.value,
            project_metadata=project_metadata or ProjectMetadata(),
        ).strip(),
        user.render(
            description=request.description, project_type=request.project_type.value
        ).strip(),
    )
