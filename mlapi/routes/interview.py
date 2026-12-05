from fastapi import APIRouter, Depends, HTTPException
from utils.logger_config import get_logger
from schemas import (
    CreateInterviewResponse,
    CreateInterviewRequest,
    AnalyzeInterviewRequest,
    GetInterviewResponse,
)
from services.firebase_setup import get_firestore_client
from services.auth_guard import require_user

logger = get_logger(__name__)  # create a logger instance to log messages

router = APIRouter(prefix="/api/interview", tags=["interview"])
from services.orchestrator import start_interview_analysis


# POST /api/interview
@router.post(
    "/",
    response_model=CreateInterviewResponse,
    summary="Create partially populated interview given after user finishes their interview.",
    description="Creates interview document populated with initial data from user's interview before it gets analyzed.",
)
async def create_interview(request: CreateInterviewRequest, uid: str = Depends(require_user)):
    if request.userId != uid:
        raise HTTPException(status_code=403, detail="Cannot create another user's interview")
    logger.info(
        f"Attempting to create new interview document for user={request.userId}..."
    )
    try:
        db = get_firestore_client()
        # convert interview pydantic object into a dictionary
        interview = request.interview.model_dump()

        # get reference to user's interview collection
        interviewRef = (
            db.collection("users").document(uid).collection("interviews")
        )

        # add interview document to user's interview using the given interview id
        await interviewRef.document(interview["id"]).set(interview)

        logger.info("Inserted new interview!")

        logger.info(f"Starting analysis on interview={interview['id']}")
        # Start analysis jobs on interview
        analysisRequest = AnalyzeInterviewRequest(
            user_id=uid, interview_id=interview["id"]
        )
        try:
            job_id = start_interview_analysis(analysisRequest)
        except Exception:
            logger.exception("Interview saved, but analysis could not be queued")
            return CreateInterviewResponse(success=True)

        return CreateInterviewResponse(job_id=job_id, success=True)
    except Exception as e:
        logger.exception("Failed to create interview")
        raise HTTPException(status_code=500, detail="Unable to save interview.") from e


# GET /api/interview
@router.get(
    "/",
    response_model=GetInterviewResponse,
    summary="Get interview document given user and interview id.",
    description="Retrieves an interview document with a given id from a user with a given id.",
)
async def get_interview(userId: str, interviewId: str, uid: str = Depends(require_user)):
    if userId != uid:
        raise HTTPException(status_code=403, detail="Cannot read another user's interview")
    db = get_firestore_client()
    logger.info(
        f"Attempting to retrieve interview document with id {interviewId} from user={userId}..."
    )
    try:
        interview = await (
            db.collection("users")
            .document(uid)
            .collection("interviews")
            .document(interviewId)
            .get()
        )
        logger.info("Retrieved interview!")
        return GetInterviewResponse(interview=interview.to_dict() if interview.exists else None)
    except Exception as e:
        logger.info(f"Failed to retrieve interview: {e}")
        return GetInterviewResponse(interview=None)


@router.get(
    "/download/{interview_id}",
    summary="Download user's interview file",
    description="Returns the audio/video file for a given interview id so the user can download it.",
)
async def download_interview(interview_id: str):
    raise HTTPException(status_code=404, detail="Download endpoint disabled")
