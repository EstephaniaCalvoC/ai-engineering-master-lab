from pydantic import BaseModel

from app.schemas.estimation import EstimationResponse
from app.services.sessions import ProjectMetadata


class SessionCreated(BaseModel):
    session_id: str


class SessionEstimationResponse(EstimationResponse):
    """The response of a session turn: the usual estimate plus the session state.

    A subclass, so `EstimationResponse` and the stateless endpoint keep their contract.
    """

    # What the session remembers about the project after this turn
    project_metadata: ProjectMetadata
    # Turns saved in the session so far, this one included. 0 when nothing was saved
    # (an out of scope reply is shown but not remembered)
    turn_number: int
