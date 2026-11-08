from typing import Annotated

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from analysis_jobs_api import router as analysis_jobs_router
from app_config import AppSettings
from auth import AuthenticatedUser, get_current_user
from card_analysis import CardAnalysisError, get_card_analysis_service
from card_detection_api import router as card_detection_router
from card_detector_factory import get_card_detector
from card_models import CardAnalysis
from cards_api import router as cards_router
from image_validation import ValidatedImage, read_validated_image
from listing_api import router as listing_router
from multi_card_preflight import validate_single_card_image

load_dotenv()

settings = AppSettings.from_environment()
app = FastAPI(
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url="/redoc" if settings.docs_enabled else None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
)
app.include_router(cards_router)
app.include_router(card_detection_router)
app.include_router(analysis_jobs_router)
app.include_router(listing_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_allowed_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def home() -> dict[str, str]:
    return {"message": "BulkMint backend is running"}


@app.get("/health", include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/me")
def me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> dict[str, str]:
    return {"user_id": str(user.user_id)}


def analyze_image(image: ValidatedImage) -> CardAnalysis:
    validate_single_card_image(image, detector=get_card_detector())
    return get_card_analysis_service().analyze(image)


@app.post("/analyze-card", response_model=CardAnalysis)
async def analyze_card(
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    file: UploadFile = File(...),
) -> CardAnalysis:
    image = await read_validated_image(file)
    try:
        return await run_in_threadpool(analyze_image, image)
    except CardAnalysisError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
