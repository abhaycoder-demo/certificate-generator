from flask import Flask, render_template, request, redirect, url_for, session
from youtube_transcript_api import YouTubeTranscriptApi
from google import genai
from google.genai import types
from pydantic import BaseModel
from dotenv import load_dotenv

import os
import re
import random
import json
from datetime import date


# =========================================================
# LOAD ENVIRONMENT
# =========================================================

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")


# =========================================================
# FLASK APP
# =========================================================

app = Flask(__name__)

app.secret_key = "skillproof-secret-key-2026"


# =========================================================
# GEMINI CLIENT
# =========================================================

if not GEMINI_API_KEY:

    print("WARNING: GEMINI_API_KEY not found in .env")

else:

    client = genai.Client(
        api_key=GEMINI_API_KEY
    )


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

    patterns = [

        r"(?:youtube\.com/watch\?v=)([^&]+)",

        r"(?:youtu\.be/)([^?]+)",

        r"(?:youtube\.com/shorts/)([^?]+)"

    ]

    for pattern in patterns:

        match = re.search(
            pattern,
            url
        )

        if match:

            return match.group(1)

    return None


# =========================================================
# GET TRANSCRIPTdef get_transcript(video_id):
    try:
        print(f"Fetching transcript for: {video_id}")

        api = YouTubeTranscriptApi()

        transcript = api.fetch(
            video_id,
            languages=["en", "hi"]
        )

        text = " ".join(
            item.text for item in transcript
        )

        print(f"Transcript fetched successfully: {len(text)} characters")

        return text.strip()

    except Exception as e:
        print("Transcript Error Type:", type(e).__name__)
        print("Transcript Error Details:", repr(e))

        return None

# =========================================================
# GENERATE AI QUESTIONS
# =========================================================

def generate_ai_questions(transcript):

    if not transcript:
        return None

    if not GEMINI_API_KEY:
        print("Gemini API key missing. Check your .env file.")
        return None

    # Gemini can handle a large context, but keeping the transcript
    # reasonably sized makes the request faster.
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

    # 2.5 Flash has a stable API endpoint and a free tier.
    # Keep a second stable model as a fallback.
    models_to_try = [
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite"
    ]

    for model_name in models_to_try:

        try:

            print(f"Trying Gemini model: {model_name}")

            response = client.models.generate_content(
                model=model_name,
                contents=prompt
            )

            raw = response.text.strip()

            # Sometimes a model wraps JSON in ```json ... ```
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*", "", raw)
                raw = re.sub(r"\s*```$", "", raw)

            data = json.loads(raw)

            result = Quiz.model_validate(data)

            valid_questions = []

            for q in result.questions:

                if len(q.options) != 4:
                    continue

                if len(set(q.options)) != 4:
                    continue

                if q.answer not in q.options:
                    continue

                valid_questions.append({
                    "question": q.question,
                    "options": q.options,
                    "answer": q.answer
                })

            if len(valid_questions) < 5:
                print("Gemini returned fewer than 5 valid questions.")
                continue

            print("AI quiz generated successfully.")

            return {
                "course_title": result.course_title,
                "questions": valid_questions[:5]
            }

        except Exception as e:

            print(f"Gemini Error with {model_name}: {type(e).__name__}: {e}")

            # Try the fallback model.
            continue

    print("All Gemini models failed.")
    return None


# =========================================================
# HOME
# =========================================================

@app.route(
    "/",
    methods=["GET", "POST"]
)
def home():

    if request.method == "POST":

        video_url = request.form.get(
            "video_url",
            ""
        ).strip()


        video_id = get_video_id(
            video_url
        )


        if not video_id:

            return render_template(

                "index.html",

                error=
                "Please enter a valid YouTube URL."

            )


        # =================================================
        # IMPORTANT
        # OLD VIDEO DATA CLEAR
        # =================================================

        session.clear()


        # Current video save

        session["video_id"] = video_id

        session["video_url"] = video_url


        return redirect(

            url_for(

                "details",

                video_id=video_id

            )

        )


    return render_template(
        "index.html"
    )


# =========================================================
# DETAILS
# =========================================================

@app.route(
    "/details/<video_id>",
    methods=["GET", "POST"]
)
def details(video_id):

    video_url = session.get(
        "video_url"
    )


    # Security check

    if session.get(
        "video_id"
    ) != video_id:

        return redirect(
            url_for("home")
        )


    if request.method == "POST":

        name = request.form.get(
            "name",
            ""
        ).strip()


        email = request.form.get(
            "email",
            ""
        ).strip()


        if not name or not email:

            return render_template(

                "details.html",

                video_id=video_id,

                video_url=video_url,

                error=
                "Please enter your name and email."

            )


        # =================================================
        # GET CURRENT VIDEO TRANSCRIPT
        # =================================================

        transcript = get_transcript(
            video_id
        )


        if not transcript:

            return render_template(

                "details.html",

                video_id=video_id,

                video_url=video_url,

                error=(
                    "Transcript is not available "
                    "for this video. Please try "
                    "another educational video."
                )

            )


        # =================================================
        # AI GENERATION
        # =================================================

        ai_quiz = generate_ai_questions(
            transcript
        )


        if not ai_quiz:

            return render_template(

                "details.html",

                video_id=video_id,

                video_url=video_url,

                error=(
                    "AI could not generate the quiz. "
                    "Check the terminal for the Gemini error, "
                    "then try again."
                )

            )


        current_questions = (
            ai_quiz["questions"]
        )


        course_title = (
            ai_quiz["course_title"]
        )


        # =================================================
        # SAVE CURRENT VIDEO DATA
        # =================================================

        session["name"] = name

        session["email"] = email

        session["questions"] = (
            current_questions
        )

        session["course_title"] = (
            course_title
        )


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
# RESULT
# =========================================================

@app.route(
    "/result",
    methods=["POST"]
)
def result():

    # Current session data

    name = session.get(
        "name"
    )

    email = session.get(
        "email"
    )

    video_id = session.get(
        "video_id"
    )

    video_url = session.get(
        "video_url"
    )

    course_title = session.get(
        "course_title",
        "SkillProof Learning"
    )

    current_questions = session.get(
        "questions",
        []
    )


    # =====================================================
    # SESSION CHECK
    # =====================================================

    if not video_id:

        return redirect(
            url_for("home")
        )


    if not current_questions:

        return redirect(
            url_for("home")
        )


    # =====================================================
    # CHECK ANSWERS
    # =====================================================

    score = 0


    for i, question in enumerate(
        current_questions
    ):

        selected_answer = request.form.get(
            f"q{i}"
        )


        correct_answer = (
            question["answer"]
        )


        if selected_answer == correct_answer:

            score += 1


    # =====================================================
    # PERCENTAGE
    # =====================================================

    total = len(
        current_questions
    )


    percentage = int(
        (score / total) * 100
    )


    # 70% passing criteria

    passed = percentage >= 70


    certificate_id = None


    if passed:

        certificate_id = (

            "SP-"
            + str(
                random.randint(
                    10000,
                    99999
                )
            )

        )


    # =====================================================
    # RESULT PAGE
    # =====================================================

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

        issue_date=date.today().strftime(
            "%d %B %Y"
        )

    )


# =========================================================
# RUN
# =========================================================

if __name__ == "__main__":

    app.run(
        debug=True
    )
