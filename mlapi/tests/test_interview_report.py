import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from schemas.audio import SentimentAnalysisResult
from schemas.interview import CompetencyMetric, Interview
from tasks import interview_report


def test_report_merges_feedback_on_the_owned_interview(monkeypatch):
    transcript = "Interviewer: Tell me about a project.\nCandidate: Um, I delivered measurable improvements."
    sentiment = SentimentAnalysisResult(sentiment_analysis=[
        {"text": "I delivered measurable improvements.", "sentiment": "POSITIVE", "confidence": 0.9},
    ])
    star = CompetencyMetric(score=0, summary="Add more detail about the result.")
    snapshot = Mock(exists=True)
    snapshot.to_dict.return_value = {"transcript": transcript, "duration": "1m 0s"}
    db = Mock()
    interviews = db.collection.return_value.document.return_value.collection
    document = interviews.return_value.document.return_value
    document.get = AsyncMock(return_value=snapshot)
    document.set = AsyncMock()

    analyze = AsyncMock(return_value=sentiment)
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=star.model_dump_json()))]
    )
    monkeypatch.setattr(interview_report, "detect_audio_sentiment", analyze)
    monkeypatch.setattr(interview_report, "get_firestore_client", lambda: db)
    monkeypatch.setattr(interview_report, "OpenAI", lambda **_: client)

    assert asyncio.run(interview_report.analyze_interview_report("owner", "interview")) is None

    analyze.assert_awaited_once_with("owner", "interview", save_review_scores=False)
    db.collection.assert_called_once_with("users")
    db.collection.return_value.document.assert_called_once_with("owner")
    interviews.assert_called_once_with("interviews")
    interviews.return_value.document.assert_called_once_with("interview")
    document.set.assert_awaited_once()
    payload, = document.set.await_args.args
    assert document.set.await_args.kwargs == {"merge": True}
    assert payload["metrics"] == {"filler_count": 1}
    scores = payload["feedback"]["overall_competency"]
    assert scores["star"]["score"] == 0
    assert "estimated" in scores["clarity"]["summary"]
    assert scores["confidence"]["score"] is not None


def test_older_interview_can_have_partial_feedback_and_metrics():
    interview = Interview(
        id="interview", date="12/05/2026", timeStarted="12:00", duration="1m 0s",
        feedback={"overall_competency": {"clarity": {"score": 0, "summary": "Existing feedback"}}},
        metrics={"filler_count": 0},
    )

    assert interview.feedback.overall_competency.clarity.score == 0
    assert interview.feedback.overall_competency.star is None
    assert interview.metrics.filler_count == 0
    assert interview.metrics.overall_score is None
