"""
Module for competency-based interview feedback analysis. Specifically focuses on the user's confidence, clarity, and engagement during their responses.
"""

from schemas import (
    CompetencyFeedback,
    OverallCompetencyFeedback
)
from schemas.audio import SentimentAnalysisResult, SentimentResult
from utils.logger_config import get_logger
from typing import List
import math
import re
from .constants import (
    FILLER_WORDS,
    HEDGE_PHRASES,
    FILLER_WEIGHT,
    HEDGE_WEIGHT,
    FILLER_HEDGE_BUFF,
    FILLER_HEDGE_SENS,
    MAX_CONFIDENCE_SCORE,
    MAX_CLARITY_SCORE,
    MIN_OPTIMAL_WPM,
    MAX_OPTIMAL_WPM,
    WPM_PENALTY,
    MAX_ENGAGEMENT_SCORE,
    BASE_ENGAGEMENT_SCORE,
    MONOTONE_PENALTY,
    MIN_SENTIMENT_VARIETY_RATIO,
    VOCABULARY_BONUS_LIMIT,
    VOCABULARY_FOR_FULL_BONUS,
    MIN_SUBSTANTIVE_WORD_LENGTH,
    SENTIMENT_BONUS_LIMIT,
    SENTIMENT_VARIETY_BONUS_RATIO,
    INTERVIEWER_SPEAKER_LABEL,
    INTERVIEWER_WPM,
    MIN_CANDIDATE_TIME_SHARE,
    MIN_SPEAKING_MINUTES,
)

logger = get_logger(__name__)

def _count_confidence_markers(transcript: str) -> dict :
    """
    Counts filler words and hedge phrases in the transcript.

    Args:
        transcript (str): The full transcript text.

    Returns:
        dict: A dictionary with counts of filler words and hedge phrases.
    """
    # Initialize counts for filler words and hedge phrases
    counts = {
        "filler_words": 0,
        "hedge_phrases": 0
    }

    # Normalize transcript to lowercase for matching
    transcript_lower = transcript.lower()
    
    # Construct regex patterns based on predefined sets of filler words and hedge phrases
    filler_pattern = r"\b({})\b".format("|".join(re.escape(word) for word in FILLER_WORDS))
    hedge_pattern = r"\b({})\b".format("|".join(re.escape(word) for word in HEDGE_PHRASES))

    # Compute filler words and hedge phrases frequencies
    counts["filler_words"] = len(re.findall(filler_pattern, transcript_lower))
    counts["hedge_phrases"] = len(re.findall(hedge_pattern, transcript_lower))

    return counts

def _analyze_confidence(transcript: str, speaking_minutes: float | None) -> CompetencyFeedback:
    counts = _count_confidence_markers(transcript)
    description = f"Detected {counts['filler_words']} filler words/phrases and {counts['hedge_phrases']} hedge phrases."
    if speaking_minutes is None:
        return CompetencyFeedback(score=None, evaluation=description + " A rate-based score requires candidate speaking time.")
    weighted_rate = (counts["filler_words"] * FILLER_WEIGHT + counts["hedge_phrases"] * HEDGE_WEIGHT) / speaking_minutes
    deduction = max(0, weighted_rate - FILLER_HEDGE_BUFF) * FILLER_HEDGE_SENS
    return CompetencyFeedback(
        score=round(max(0, MAX_CONFIDENCE_SCORE - deduction), 2),
        evaluation=description + f" Weighted marker rate: {weighted_rate:.1f} per minute. This is a transcript-based indicator, not a direct measure of confidence.",
    )


# Common words that carry little meaning; excluded when measuring substantive vocabulary for engagement.
_STOPWORDS = {
    "that", "this", "with", "have", "from", "they", "their", "there", "then", "than", "them",
    "were", "what", "when", "where", "which", "while", "would", "could", "should", "about",
    "just", "like", "really", "very", "into", "your", "yours", "been", "being", "also", "some",
    "because", "will", "well", "know", "mean", "think", "kind", "sort", "maybe", "okay", "yeah",
}


def split_transcript(transcript: str | List[str] | None) -> tuple[str, str]:
    """
    Splits an interview transcript into the candidate's speech and the interviewer's speech.

    The frontend stores the transcript as lines of the form "<Speaker>: <text>", where the AI avatar's
    lines are labelled "Interviewer" and the candidate's lines are labelled with their name.
    Lines without a speaker label are attributed to the candidate.

    Args:
        transcript (str | List[str] | None): Transcript as a single string or a list of dialogue lines.

    Returns:
        tuple[str, str]: (candidate_text, interviewer_text)
    """
    if not transcript:
        return "", ""

    text = "\n".join(transcript) if isinstance(transcript, list) else transcript
    lines = text.replace("\\n", "\n").splitlines()

    candidate_lines, interviewer_lines = [], []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        speaker, sep, text = line.partition(":")
        if sep and speaker.strip().lower() == INTERVIEWER_SPEAKER_LABEL:
            interviewer_lines.append(text.strip())
        elif sep and len(speaker.split()) <= 3:
            # "<Name>: text" -> candidate line (short prefix = speaker label, not a sentence containing a colon)
            candidate_lines.append(text.strip())
        else:
            candidate_lines.append(line)

    return " ".join(candidate_lines), " ".join(interviewer_lines)


def parse_duration_seconds(duration: str | int | float | None) -> float:
    """
    Converts an interview duration into seconds.

    Args:
        duration: Either a number of seconds or a string formatted as "MMm SSs" (e.g. "5m 30s").

    Returns:
        float: Duration in seconds (0.0 if it cannot be parsed).
    """
    if duration is None:
        return 0.0
    if isinstance(duration, (int, float)):
        return float(max(duration, 0))

    minutes = re.search(r"(\d+(?:\.\d+)?)\s*m", duration)
    seconds = re.search(r"(\d+(?:\.\d+)?)\s*s", duration)
    if not minutes and not seconds:
        return 0.0
    return (float(minutes.group(1)) if minutes else 0.0) * 60 + (float(seconds.group(1)) if seconds else 0.0)


def estimate_candidate_speaking_minutes(duration_seconds: float, interviewer_text: str) -> float:
    """
    Estimates how long the candidate spent answering, since per-turn timestamps aren't stored.

    The interviewer's talk time is estimated from its word count at INTERVIEWER_WPM and subtracted from
    the session duration. The result is bounded below so a long interviewer monologue or a tiny session
    can't produce an absurd WPM.

    Args:
        duration_seconds (float): Total session duration in seconds.
        interviewer_text (str): Everything the interviewer said.

    Returns:
        float: Estimated candidate speaking time in minutes.
    """
    interviewer_seconds = len(interviewer_text.split()) / INTERVIEWER_WPM * 60
    candidate_seconds = max(duration_seconds - interviewer_seconds, duration_seconds * MIN_CANDIDATE_TIME_SHARE)
    return max(candidate_seconds / 60.0, MIN_SPEAKING_MINUTES)


def _analyze_communication_clarity(
    candidate_text: str,
    speaking_minutes: float | None,
) -> CompetencyFeedback:
    """
    Analyzes communication clarity based on the candidate's pacing (words per minute).
    Could be extended in the future with grammar or sentence-structure checks.

    Args:
        candidate_text (str): Everything the candidate said.
        speaking_minutes (float): Estimated time the candidate spent speaking, in minutes.

    Returns:
        CompetencyFeedback: Score (0 - MAX_CLARITY_SCORE) and evaluation on communication clarity
    """
    logger.info("Analyzing communication clarity from interview transcript.")

    word_count = len(candidate_text.split())
    if word_count == 0:
        logger.warning("No candidate speech found; clarity score set to 0.")
        return CompetencyFeedback(
            score=0,
            evaluation="We couldn't detect any spoken answers, so clarity couldn't be measured. Make sure your microphone is picking you up.",
        )

    if speaking_minutes is None:
        return CompetencyFeedback(score=None, evaluation="Speech-rate scoring requires candidate speaking time.")

    speech_rate = word_count / max(speaking_minutes, MIN_SPEAKING_MINUTES)  # words per minute (WPM)

    # speech rate within optimal range
    if MIN_OPTIMAL_WPM <= speech_rate <= MAX_OPTIMAL_WPM:
        clarity_score = MAX_CLARITY_SCORE
        evaluation = f"Excellent pacing at {int(speech_rate)} WPM; your delivery was very clear and easy to follow."
    # speech rate too slow
    elif speech_rate < MIN_OPTIMAL_WPM:
        deviation = (MIN_OPTIMAL_WPM - speech_rate) * WPM_PENALTY
        clarity_score = max(0, MAX_CLARITY_SCORE - deviation)
        evaluation = f"Your pacing was a bit slow at {int(speech_rate)} WPM; aim for {MIN_OPTIMAL_WPM}-{MAX_OPTIMAL_WPM} WPM by trimming long pauses between ideas."
    # speech rate too fast
    else:
        deviation = (speech_rate - MAX_OPTIMAL_WPM) * WPM_PENALTY
        clarity_score = max(0, MAX_CLARITY_SCORE - deviation)
        evaluation = f"Your pacing was quite fast at {int(speech_rate)} WPM; consider slowing down to give the interviewer time to process your key points."

    result = CompetencyFeedback(score=round(clarity_score, 2), evaluation=evaluation)
    logger.info(f"Communication clarity analysis complete with score: {result.score}.")
    return result


def _count_substantive_vocabulary(candidate_text: str) -> int:
    """
    Counts distinct substantive words (longer words that aren't common filler/stopwords).
    """
    words = re.findall(r"[a-z']+", candidate_text.lower())
    return len({
        w for w in words
        if len(w) >= MIN_SUBSTANTIVE_WORD_LENGTH and w not in _STOPWORDS
    })


def _analyze_engagement(
    sentiments: List[SentimentResult],
    candidate_text: str,
) -> CompetencyFeedback:
    """
    Analyzes how engaging the candidate's responses were, based on how expressive their tone was
    (share of non-neutral sentiment segments) and how varied and substantive their vocabulary was.

    Args:
        sentiments (List[SentimentResult]): Per-sentence sentiment analysis of the candidate's answers.
        candidate_text (str): Everything the candidate said.

    Returns:
        CompetencyFeedback: Score (0 - MAX_ENGAGEMENT_SCORE) and evaluation on engagement level
    """
    logger.info("Analyzing engagement from interview transcript.")

    score = BASE_ENGAGEMENT_SCORE
    evaluations = []

    # Tone: avoid mostly NEUTRAL responses; a mix of POSITIVE/NEGATIVE keeps the interviewer engaged.
    labels = [str(getattr(s.sentiment, "value", s.sentiment)).upper() for s in sentiments]
    total_segments = len(labels)
    if total_segments > 0:
        neutral_ratio = labels.count("NEUTRAL") / total_segments
        emotion_variety = 1.0 - neutral_ratio  # proportion of non-neutral segments

        if emotion_variety < MIN_SENTIMENT_VARIETY_RATIO:
            score -= MONOTONE_PENALTY
            evaluations.append(
                f"The sentiment distribution was fairly flat, with {round(neutral_ratio * 100)}% of candidate text segments classified as neutral."
            )
        else:
            # full bonus once SENTIMENT_VARIETY_BONUS_RATIO of responses are expressive
            score += min(emotion_variety / SENTIMENT_VARIETY_BONUS_RATIO, 1) * SENTIMENT_BONUS_LIMIT
            evaluations.append(
                f"{round(emotion_variety * 100)}% of candidate text segments were classified as non-neutral."
            )
    else:
        evaluations.append("Text sentiment analysis wasn't available for this interview.")

    # Vocabulary: reward varied, substantive word choice (replaces AssemblyAI keyword highlights, which are no longer collected).
    vocabulary = _count_substantive_vocabulary(candidate_text)
    score += min(vocabulary / VOCABULARY_FOR_FULL_BONUS, 1) * VOCABULARY_BONUS_LIMIT
    if vocabulary < VOCABULARY_FOR_FULL_BONUS / 2:
        evaluations.append(
            f"You used {vocabulary} distinct substantive words; add specific details, tools, and outcomes to make your answers more compelling."
        )
    else:
        evaluations.append(f"You used a rich vocabulary of {vocabulary} distinct substantive words.")

    result = CompetencyFeedback(
        score=round(min(max(score, 0), MAX_ENGAGEMENT_SCORE), 2),
        evaluation=" ".join(evaluations),
    )
    logger.info(f"Engagement analysis complete with score: {result.score}.")
    return result


def generate_clarity_and_engagement(
    transcript: str | List[str] | None,
    duration: str | int | float | None,
    sentiment_result: SentimentAnalysisResult | None,
) -> dict:
    """
    Computes the Clarity and Engagement review-screen metrics for an interview.

    Args:
        transcript: Interview transcript as stored on the interview document.
        duration: Interview duration as stored on the interview document ("MMm SSs") or seconds.
        sentiment_result (SentimentAnalysisResult | None): Sentiment analysis of the candidate's answers.

    Returns:
        dict: {"clarity": {"score", "summary"}, "engagement": {"score", "summary"}} matching the
              CompetencyMetric schema used by Feedback.overall_competency.
    """
    candidate_text, interviewer_text = split_transcript(transcript)
    speaking_minutes = estimate_candidate_speaking_minutes(parse_duration_seconds(duration), interviewer_text)

    clarity = _analyze_communication_clarity(candidate_text, speaking_minutes)
    engagement = _analyze_engagement(sentiment_result.sentiment_analysis if sentiment_result else [], candidate_text)

    return {
        "clarity": {"score": round(clarity.score), "summary": clarity.evaluation},
        "engagement": {"score": round(engagement.score), "summary": engagement.evaluation},
    }


def generate_competency_feedback(
    audio_analysis: SentimentAnalysisResult,
    *,
    candidate_transcript: str,
    candidate_speaking_seconds: float | None = None,
    speaking_time_estimated: bool = False,
) -> OverallCompetencyFeedback:
    """Score candidate speech and leave timing-dependent metrics empty without timing."""
    if not candidate_transcript.strip():
        raise ValueError("Candidate transcript must not be empty.")

    speaking_minutes = None
    if candidate_speaking_seconds is not None and math.isfinite(candidate_speaking_seconds) and candidate_speaking_seconds > 0:
        speaking_minutes = candidate_speaking_seconds / 60

    clarity = _analyze_communication_clarity(candidate_transcript, speaking_minutes)
    confidence = _analyze_confidence(candidate_transcript, speaking_minutes)
    engagement = _analyze_engagement(audio_analysis.sentiment_analysis, candidate_transcript)
    if speaking_minutes is not None and speaking_time_estimated:
        timing_note = " Candidate speaking time is estimated from session duration and interviewer text."
        clarity.evaluation += timing_note
        confidence.evaluation += timing_note

    components = (clarity, confidence, engagement)
    scores = [item.score for item in components if item.score is not None]
    overall = round(sum(scores), 2) if len(scores) == len(components) else None
    summary = (
        "Legacy competency indicators (sum out of 30)."
        if overall is not None else "Overall scoring is unavailable because one or more inputs are missing."
    )
    return OverallCompetencyFeedback(
        communication_clarity=clarity,
        confidence=confidence,
        engagement=engagement,
        overall_score=overall,
        summary=summary + "\n" + "\n".join(item.evaluation for item in components),
    )
