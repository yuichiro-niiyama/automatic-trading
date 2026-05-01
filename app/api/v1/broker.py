from fastapi import APIRouter, Depends, HTTPException, status

from app.core.config import Settings, get_settings
from app.schemas.broker import BrokerStatusResponse
from app.services.broker_service import BrokerService

router = APIRouter(prefix="/broker")


@router.get("/status", response_model=BrokerStatusResponse)
def broker_status(settings: Settings = Depends(get_settings)) -> BrokerStatusResponse:
    result = BrokerService(settings).check_opend_status()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result
