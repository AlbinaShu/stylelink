from fastapi import APIRouter, HTTPException

from app.schemas.body_advice import BodyAdviceRequest, BodyAdviceResponse
from app.services.body_advice import body_advice

router = APIRouter()


@router.post("", response_model=BodyAdviceResponse)
async def recommend_for_body(data: BodyAdviceRequest):
    try:
        return body_advice(data)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
