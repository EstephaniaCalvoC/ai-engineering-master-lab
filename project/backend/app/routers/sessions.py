from fastapi import APIRouter, Depends, status

from app.config.logger import get_logger
from app.routers.auth import require_api_key
from app.schemas.session import SessionCreated
from app.services.sessions import get_session_store

logger = get_logger(__name__)

# Authentication is set on the router, so every route added to it is protected
router = APIRouter(
    prefix="/api/v1", tags=["sessions"], dependencies=[Depends(require_api_key)]
)


@router.post(
    "/sessions", response_model=SessionCreated, status_code=status.HTTP_201_CREATED
)
async def create_session():
    session = get_session_store().create()
    logger.info("session_created", session_id=session.session_id[:8])
    return SessionCreated(session_id=session.session_id)
