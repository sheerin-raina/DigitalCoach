"""
Unit tests for the Clarity and Engagement review-screen scores.
Run from mlapi/: python -m pytest tests/test_clarity_engagement.py
"""

from schemas.audio import SentimentAnalysisResult, SentimentResult
from tasks.helpers.competency_feedback import (
    _analyze_communication_clarity,
    _analyze_engagement,
    generate_competency_feedback,
)
from tasks.helpers.constants import MAX_CLARITY_SCORE, MAX_ENGAGEMENT_SCORE


def _words(n):
    """n distinct alphabetic, non-stopword words."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    return " ".join("word" + letters[i // 26] + letters[i % 26] for i in range(n))


def _sentiment(*labels):
    return SentimentAnalysisResult(
        sentiment_analysis=[SentimentResult(text="x", sentiment=label, confidence=0.9) for label in labels]
    )


# ---------- clarity ----------

def test_clarity_unscored_without_speaking_time():
    result = _analyze_communication_clarity(_words(100), None)
    assert result.score is None
    assert "wasn't recorded" in result.evaluation


def test_clarity_optimal_pacing_gets_full_score():
    result = _analyze_communication_clarity(_words(135), 60)
    assert result.score == MAX_CLARITY_SCORE
    assert "135 WPM" in result.evaluation


def test_clarity_penalizes_slow_and_fast():
    slow = _analyze_communication_clarity(_words(100), 60)  # 20 below the range
    fast = _analyze_communication_clarity(_words(180), 60)  # 30 above the range
    assert slow.score == 8.0 and "slowly" in slow.evaluation
    assert fast.score == 7.0 and "quickly" in fast.evaluation


def test_clarity_never_negative():
    assert _analyze_communication_clarity(_words(600), 60).score == 0


# ---------- engagement ----------

def test_engagement_expressive_and_rich_vocabulary_reaches_max():
    result = _analyze_engagement(_sentiment("POSITIVE", "NEGATIVE", "NEUTRAL"), _words(50))
    assert result.score == MAX_ENGAGEMENT_SCORE


def test_engagement_monotone_and_thin_vocabulary_is_penalized():
    result = _analyze_engagement(_sentiment(*["NEUTRAL"] * 10), "")
    assert result.score == 2.5
    assert "enthusiasm" in result.evaluation


def test_engagement_unscored_without_sentiment():
    assert _analyze_engagement(_sentiment(), _words(50)).score is None


def test_engagement_ignores_stopwords_and_short_words():
    filler = "I think that this is really just like what we did and so on " * 10
    result = _analyze_engagement(_sentiment("POSITIVE", "NEUTRAL", "NEUTRAL"), filler)
    # base 5 + full tone bonus 2 (33% expressive ~ 0.95 of 2) + 0 vocabulary
    assert result.score < 7.1
    assert "0 distinct substantive words" in result.evaluation


# ---------- combined ----------

def test_competency_feedback_uses_speaking_time_for_clarity():
    sentiment = _sentiment("POSITIVE", "NEUTRAL")
    timed = generate_competency_feedback(sentiment, candidate_transcript=_words(130), candidate_speaking_seconds=60)
    untimed = generate_competency_feedback(sentiment, candidate_transcript=_words(130))
    assert timed.communication_clarity.score == MAX_CLARITY_SCORE
    assert untimed.communication_clarity.score is None
    assert timed.engagement.score == untimed.engagement.score == MAX_ENGAGEMENT_SCORE
