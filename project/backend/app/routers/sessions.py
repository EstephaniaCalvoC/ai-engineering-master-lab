from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.config import get_service_settings
from app.config.logger import get_logger
from app.guardrails.input import InputGuardrailViolation
from app.routers.auth import require_api_key
from app.routers.errors import input_blocked_error, llm_http_error
from app.schemas.estimation import (
    DESCRIPTION_MAX_LENGTH,
    DetailLevel,
    EstimationRequest,
    OutputFormat,
    ProjectType,
)
from app.schemas.session import (
    SUMMARY_TITLE_MAX,
    SessionCreated,
    SessionDetail,
    SessionEstimationResponse,
    SessionList,
    SessionMessage,
    SessionOptions,
    SessionSummary,
)
from app.services.attachments import (
    Attachment,
    AttachmentError,
    AttachmentTooLarge,
    AttachmentUnreadable,
    UnsupportedAttachmentType,
    append_to_transcript,
    extract_attachments,
    safe_filename,
)
from app.services.llm import LLMError
from app.services.session_estimation import generate_session_estimate
from app.services.sessions import get_session_store

logger = get_logger(__name__)

# Authentication is set on the router, so every route added to it is protected
router = APIRouter(
    prefix="/api/v1", tags=["sessions"], dependencies=[Depends(require_api_key)]
)

# Which status each attachment error gets (D8)
ATTACHMENT_STATUS = {
    UnsupportedAttachmentType: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    AttachmentTooLarge: status.HTTP_413_CONTENT_TOO_LARGE,
    AttachmentUnreadable: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


@router.post(
    "/sessions", response_model=SessionCreated, status_code=status.HTTP_201_CREATED
)
async def create_session():
    session = get_session_store().create()
    logger.info("session_created", session_id=session.session_id[:8])
    return SessionCreated(session_id=session.session_id)


@router.get("/sessions", response_model=SessionList)
async def list_sessions():
    """The sessions that have an estimate, the latest worked on first.

    There are no users yet, so every holder of the API key sees every session.
    """
    return SessionList(
        sessions=[
            SessionSummary(
                session_id=session.session_id,
                project_name=session.metadata.project_name,
                first_message=session.turns[0].text.strip()[:SUMMARY_TITLE_MAX],
                turn_number=session.turn_number,
                created_at=session.created_at,
                updated_at=session.updated_at,
            )
            for session in get_session_store().list_active()
        ]
    )


@router.get("/sessions/{session_id}", response_model=SessionDetail)
async def get_session(session_id: str):
    session = get_session_store().get(session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found."
        )
    if not session.turns:
        # Created but never estimated: there is nothing to show yet
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The session has no estimate yet.",
        )
    return SessionDetail(
        session_id=session.session_id,
        project_metadata=session.metadata,
        turn_number=session.turn_number,
        created_at=session.created_at,
        updated_at=session.updated_at,
        conversation=[
            SessionMessage(text=turn.text, attachments=turn.attachments)
            for turn in session.turns
        ],
        options=SessionOptions(**session.turns[-1].options),
        estimates=[turn.response for turn in session.turns],
    )


async def _read_attachments(files: list[UploadFile]) -> list[Attachment]:
    """The uploaded files as bytes. At most one byte more than the limit is read from
    each file, so an oversized file is rejected without loading all of it."""
    limit = get_service_settings().ATTACHMENT_MAX_FILE_BYTES + 1
    return [
        Attachment(safe_filename(file.filename), await file.read(limit))
        for file in files
    ]


@router.post(
    "/sessions/{session_id}/estimate", response_model=SessionEstimationResponse
)
async def estimate_in_session(
    session_id: str,
    transcript: Annotated[str, Form(max_length=DESCRIPTION_MAX_LENGTH)] = "",
    attachments: Annotated[list[UploadFile] | None, File()] = None,
    project_type: Annotated[ProjectType, Form()] = ProjectType.WEB_SAAS,
    detail_level: Annotated[DetailLevel, Form()] = DetailLevel.DETAILED,
    output_format: Annotated[OutputFormat, Form()] = OutputFormat.NARRATIVE,
):
    session = get_session_store().get(session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found."
        )
    # Both are optional, but a turn needs at least one of them. There is no minimum
    # length: a follow-up can be a single file or a short correction.
    if not transcript.strip() and not attachments:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Send a message, an attachment or both.",
        )

    try:
        extracted = await extract_attachments(
            await _read_attachments(attachments or []), get_service_settings()
        )
    except AttachmentError as exc:
        raise HTTPException(
            status_code=ATTACHMENT_STATUS[type(exc)],
            detail={"filename": exc.filename, "message": exc.message},
        ) from exc

    user_text = append_to_transcript(transcript, extracted)
    # Not validated on purpose: the description limits (a minimum, and a maximum that the
    # attachments exceed) do not apply to the text of a turn. The fields are already
    # validated by the form parameters.
    request = EstimationRequest.model_construct(
        description=user_text,
        project_type=project_type,
        detail_level=detail_level,
        output_format=output_format,
    )
    try:
        return await generate_session_estimate(
            session,
            request,
            user_text,
            attachment_count=len(extracted),
            transcript=transcript,
            attachment_names=[item.filename for item in extracted],
        )
    except InputGuardrailViolation as exc:
        raise input_blocked_error(exc) from exc
    except LLMError as exc:
        error = llm_http_error("session_estimate", exc)
        if error is None:
            raise
        raise error from exc
