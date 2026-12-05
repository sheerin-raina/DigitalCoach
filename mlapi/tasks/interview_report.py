"""Generate and persist a report after sentiment analysis succeeds."""
import os
import re

from openai import OpenAI
from schemas.audio import SentimentAnalysisResult
from schemas.interview import CompetencyMetric, InterviewReport
from services.firebase_setup import get_firestore_client
from tasks.audio_analysis import detect_audio_sentiment
from tasks.helpers.competency_feedback import (
    _count_confidence_markers,
    estimate_candidate_speaking_minutes,
    generate_competency_feedback,
    parse_duration_seconds,
    split_transcript,
)
from tasks.prompts import INTERVIEW_STAR_REPORT_PROMPT


def build_interview_report(
    sentiment: SentimentAnalysisResult,
    star: CompetencyMetric,
    transcript: str | list[str] | None = None,
    duration: str | None = None,
) -> InterviewReport:
    candidate_text, interviewer_text = split_transcript(transcript)
    if not candidate_text:
        candidate_text = " ".join(segment.text.strip() for segment in sentiment.sentiment_analysis).strip()
    duration_seconds = parse_duration_seconds(duration)
    estimated_seconds = (
        estimate_candidate_speaking_minutes(duration_seconds, interviewer_text) * 60
        if duration_seconds > 0 and interviewer_text else None
    )
    competency = generate_competency_feedback(
        sentiment,
        candidate_transcript=candidate_text,
        candidate_speaking_seconds=estimated_seconds,
        speaking_time_estimated=estimated_seconds is not None,
    )
    markers = _count_confidence_markers(candidate_text)
    def metric(item):
        return {"score": item.score, "summary": item.evaluation}
    return InterviewReport.model_validate({
        "feedback": {
            "ai_feedback": star.summary + "\n" + competency.summary,
            "overall_competency": {
                "star": star.model_dump(),
                "clarity": metric(competency.communication_clarity),
                "confidence": metric(competency.confidence),
                "engagement": metric(competency.engagement),
            },
        },
        "metrics": {
            "filler_count": markers["filler_words"],
            # Total interview duration is not candidate speaking time. Do not
            # invent WPM, average only available competencies, or use sentiment
            # classification confidence as a performance score.
            "wpm": None,
            "overall_score": None,
        },
    })


async def analyze_interview_report(user_id: str, interview_id: str) -> None:
    """RQ completes only after validation and Firestore report persistence.

    Sentiment is saved separately by its existing task; if STAR generation or
    report saving fails, the job fails while preserving the saved transcript
    and sentiment for inspection.
    """
    sentiment = await detect_audio_sentiment(user_id, interview_id, save_review_scores=False)
    document = get_firestore_client().collection("users").document(user_id).collection("interviews").document(interview_id)
    snapshot = await document.get()
    if not snapshot.exists:
        raise ValueError("Interview no longer exists.")
    interview = snapshot.to_dict()
    transcript = interview.get("transcript")
    candidate_text, _ = split_transcript(transcript)
    if not candidate_text:
        candidate_text = " ".join(segment.text.strip() for segment in sentiment.sentiment_analysis).strip()
    if not candidate_text.strip():
        raise ValueError("No candidate statements were available for STAR analysis.")
    client = OpenAI(base_url=os.getenv("LM_BASE_URL"), api_key=os.getenv("LM_API_KEY"))
    response = client.chat.completions.create(
        model=os.getenv("MODEL"),
        messages=[
            {"role": "system", "content": INTERVIEW_STAR_REPORT_PROMPT},
            {"role": "user", "content": candidate_text},
        ],
    )
    content = (response.choices[0].message.content or "").strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", content, re.DOTALL | re.IGNORECASE)
    if fenced:
        content = fenced.group(1).strip()
    star = CompetencyMetric.model_validate_json(content)
    report = build_interview_report(sentiment, star, transcript, interview.get("duration"))
    payload = report.model_dump(mode="json")
    del payload["feedback"]["sentiment"]
    del payload["metrics"]["wpm"]
    del payload["metrics"]["overall_score"]
    await document.set(payload, merge=True)
