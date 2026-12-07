from flask import Flask, render_template, request, redirect, url_for, session
from youtube_transcript_api import YouTubeTranscriptApi
from google import genai
from pydantic import BaseModel
from dotenv import load_dotenv

import os
import re
import random
import json
from datetime import date
from urllib.parse import urlparse, parse_qs


# =========================================================
# LOAD ENVIRONMENT VARIABLES
# =========================================================

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
FLASK_SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "change-this-secret-key")

# Create Gemini client only when an API key is available.
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


# =========================================================
# FLASK APP
# =========================================================

app = Flask(__name__)
app.secret_key = FLASK_SECRET_KEY


# =========================================================
# AI QUESTION STRUCTURE
# =========================================================

class Question(BaseModel):
    question: str
    options: list[str]
    answer: str


class Quiz(BaseModel):
    course_title: str
    questions: list[Question]


# =========================================================
# YOUTUBE VIDEO ID
# =========================================================

def get_video_id(url):
    """Extract a YouTube video ID from common YouTube URL formats."""
    if not url:
        return None

    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()

        if host in ("youtu.be", "www.youtu.be"):
            video_id = parsed.path.strip("/").split("/")[0]

        elif host in (
            "youtube.com",
            "www.youtube.com",
            "m.youtube.com",
            "music.youtube.com",
        ):
            if parsed.path == "/watch":
                video_id = parse_qs(parsed.query).get("v", [None])[0]
            elif parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
                parts = parsed.path.strip("/").split("/")
                video_id = parts[1] if len(parts) > 1 else None
            else:
                video_id = None
        else:
            video_id = None

        # Standard YouTube video IDs contain 11 URL-safe characters.
        if video_id and re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            return video_id

    except Exception as e:
        print("YouTube URL Error:", type(e).__name__, repr(e))

    return None


# =========================================================
# GET YOUTUBE TRANSCRIPT
# =========================================================

def get_transcript(video_id):
    """
    Fetch the video's English or Hindi transcript.
    Keep this function at module level (no indentation before def).
    """
    try:
        print(f"Fetching transcript for video: {video_id}")

        api = YouTubeTranscriptApi()
        transcript = api.fetch(video_id, languages=["en", "hi"])

        transcript_text = " ".join(
            item.text for item in transcript
        ).strip()

        if not transcript_text:
            print("Transcript Error: Transcript was empty.")
            return None

        print(
            "Transcript fetched successfully:",
            len(transcript_text),
            "characters"
        )
        return transcript_text

    except Exception as e:
        # The exact exception helps distinguish disabled/missing captions
        # from a network or cloud-IP blocking issue on Render.
        print("Transcript Error Type:", type(e).__name__)
        print("Transcript Error Details:", repr(e))
        return None


# =========================================================
# GENERATE AI QUESTIONS
# =========================================================

def generate_ai_questions(transcript):
    if not transcript:
        print("Cannot generate quiz: transcript is empty.")
        return None

    if client is None:
        print("Gemini API key missing. Set GEMINI_API_KEY in .env/Render.")
        return None

    # Keep the prompt within a practical size.
    transcript = transcript[:50000]

    prompt = f"""
You are an expert educational assessment generator.

Create EXACTLY 5 high-quality multiple-choice questions ONLY from
the YouTube transcript below.

RULES:
1. Every question must be answerable from the transcript.
2. Do NOT use outside knowledge.
3. Each question must have exactly 4 different options.
4. There must be exactly one correct answer.
5. The correct answer must exactly match one option.
6. Questions should test concepts and understanding, not just random words.
7. Determine a short course title from the transcript.
8. Return ONLY valid JSON. Do not use markdown fences.

Required JSON format:
{{
  "course_title": "Short course title",
  "questions": [
    {{
      "question": "Question text",
      "options": ["Option 1", "Option 2", "Option 3", "Option 4"],
      "answer": "Exactly one option from the options list"
    }}
  ]
}}

VIDEO TRANSCRIPT:
{transcript}
"""

    # Keep the configured model names here. If the Gemini logs report
    # "model not found", replace these with model IDs enabled for your API key.
    models_to_try = [
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
    ]

    for model_name in models_to_try:
        try:
            print(f"Trying Gemini model: {model_name}")

            response = client.models.generate_content(
                model=model_name,
                contents=prompt
            )

            raw = (response.text or "").strip()

            if not raw:
                raise ValueError("Gemini returned an empty response.")

            # Remove optional Markdown JSON fences.
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*", "", raw)
                raw = re.sub(r"\s*```$", "", raw)

            data = json.loads(raw)
            result = Quiz.model_validate(data)

            valid_questions = []
            for q in result.questions:
                # Reject malformed questions/options.
                if len(q.options) != 4:
                    continue
                if len(set(q.options)) != 4:
                    continue
                if q.answer not in q.options:
                    continue
                if not q.question.strip():
                    continue

                valid_questions.append({
                    "question": q.question,
                    "options": q.options,
                    "answer": q.answer
                })

            if len(valid_questions) < 5:
                print(
                    f"{model_name} returned only "
                    f"{len(valid_questions)} valid questions."
                )
                continue

            print("AI quiz generated successfully.")
            return {
                "course_title": result.course_title,
                "questions": valid_questions[:5]
            }

        except Exception as e:
            print(
                f"Gemini Error with {model_name}: "
                f"{type(e).__name__}: {e}"
            )

    print("All configured Gemini models failed.")
    return None


# =========================================================
# HOME
# =========================================================

@app.route("/", methods=["GET", "POST"])
def home():
    if request.method == "POST":
        video_url = request.form.get("video_url", "").strip()
        video_id = get_video_id(video_url)

        if not video_id:
            return render_template(
                "index.html",
                error="Please enter a valid YouTube URL."
            )

        # Clear data belonging to the previous video/session.
        session.clear()
        session["video_id"] = video_id
        session["video_url"] = video_url

        return redirect(
            url_for("details", video_id=video_id)
        )

    return render_template("index.html")


# =========================================================
# DETAILS + QUIZ GENERATION
# =========================================================

@app.route("/details/<video_id>", methods=["GET", "POST"])
def details(video_id):
    video_url = session.get("video_url")

    # Make sure this video ID belongs to the current session.
    if session.get("video_id") != video_id:
        return redirect(url_for("home"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()

        if not name or not email:
            return render_template(
                "details.html",
                video_id=video_id,
                video_url=video_url,
                error="Please enter your name and email."
            )

        # Fetch transcript for the current video.
        transcript = get_transcript(video_id)

        if not transcript:
            return render_template(
                "details.html",
                video_id=video_id,
                video_url=video_url,
                error=(
                    "Transcript could not be fetched for this video. "
                    "Try another video with captions enabled. "
                    "If this happens for every video on Render, check "
                    "the Render logs for the exact Transcript Error."
                )
            )

        # Generate questions from transcript.
        ai_quiz = generate_ai_questions(transcript)

        if not ai_quiz:
            return render_template(
                "details.html",
                video_id=video_id,
                video_url=video_url,
                error=(
                    "AI could not generate the quiz. Check the Render "
                    "terminal/logs for the Gemini error, then try again."
                )
            )

        current_questions = ai_quiz["questions"]
        course_title = ai_quiz["course_title"]

        # Save quiz data in the Flask session.
        session["name"] = name
        session["email"] = email
        session["questions"] = current_questions
        session["course_title"] = course_title

        return render_template(
            "quiz.html",
            name=name,
            email=email,
            video_id=video_id,
            video_url=video_url,
            course_title=course_title,
            questions=current_questions
        )

    return render_template(
        "details.html",
        video_id=video_id,
        video_url=video_url
    )


# =========================================================
# RESULT + CERTIFICATE
# =========================================================

@app.route("/result", methods=["POST"])
def result():
    name = session.get("name")
    email = session.get("email")
    video_id = session.get("video_id")
    video_url = session.get("video_url")
    course_title = session.get("course_title", "SkillProof Learning")
    current_questions = session.get("questions", [])

    if not video_id or not current_questions:
        return redirect(url_for("home"))

    score = 0

    for i, question in enumerate(current_questions):
        selected_answer = request.form.get(f"q{i}")
        correct_answer = question.get("answer")

        if selected_answer == correct_answer:
            score += 1

    total = len(current_questions)
    if total == 0:
        return redirect(url_for("home"))

    percentage = int((score / total) * 100)
    passed = percentage >= 70

    certificate_id = None
    if passed:
        certificate_id = (
            "SP-" + str(random.randint(10000, 99999))
        )

    return render_template(
        "result.html",
        name=name,
        email=email,
        score=score,
        total=total,
        percentage=percentage,
        passed=passed,
        certificate_id=certificate_id,
        video_id=video_id,
        video_url=video_url,
        course_title=course_title,
        issue_date=date.today().strftime("%d %B %Y")
    )


# =========================================================
# RUN
# =========================================================

if __name__ == "__main__":
    # debug=False is safer for deployment.
    app.run(debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
