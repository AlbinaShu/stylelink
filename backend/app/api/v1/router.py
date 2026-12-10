from app.api.v1.marketplace_alternatives import router as marketplace_alternatives_router
from fastapi import APIRouter
from app.api.v1.auth import router as auth_router
from app.api.v1.users import router as users_router
from app.api.v1.profile import router as profile_router
from app.api.v1.generations import router as generations_router
from app.api.v1.feedback import router as feedback_router
from app.api.v1.favorites import router as favorites_router
from app.api.v1.outfit_presentation import router as outfit_presentation_router
from app.api.v1.body_advice import router as body_advice_router

from app.api.v1.experiment_events import router as experiment_events_router
from app.api.v1.survey import router as survey_router
from app.api.v1.survey_email import router as survey_email_router
api_router = APIRouter()
api_router.include_router(body_advice_router, prefix="/body-advice", tags=["Body advice"])
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
api_router.include_router(users_router, prefix="/users", tags=["users"])
api_router.include_router(profile_router, prefix="/profile", tags=["Profile"])
api_router.include_router(generations_router, prefix="/generations", tags=["Generations"])
api_router.include_router(favorites_router, prefix="/favorites", tags=["Favorites"])
api_router.include_router(outfit_presentation_router, prefix="/outfits/presentation", tags=["Outfit presentation"])
api_router.include_router(experiment_events_router, prefix="/experiment-events", tags=["Experiment Events"])
api_router.include_router(survey_router, prefix="/survey", tags=["Survey"])
api_router.include_router(survey_email_router, prefix="/survey/email", tags=["Survey Email"])

api_router.include_router(feedback_router, prefix="/feedback", tags=["Feedback"])

api_router.include_router(marketplace_alternatives_router, prefix="/marketplaces", tags=["Marketplace alternatives"])
