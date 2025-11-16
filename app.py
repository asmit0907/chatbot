# app.py
import os
import json
import textwrap
from flask import Flask, request, jsonify
from flask_cors import CORS

from flask import render_template


# optional: google generative ai (Gemini)
try:
    import google.generativeai as genai
    HAS_GEMINI = True
except Exception:
    HAS_GEMINI = False

# ---------------------------
# Flask Setup
# ---------------------------
app = Flask(__name__)
CORS(app)

@app.route("/chatbot")
def chatbot_page():
    return render_template("index.html")

# ---------------------------
# Load JSON Data (safe)
# ---------------------------
DATA_PATH = "mit_data.json"
if not os.path.isfile(DATA_PATH):
    # don't crash — allow dev to still run and test Gemini-only
    DATA = {}
    app.logger.warning(f"{DATA_PATH} not found. JSON search will be disabled.")
else:
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        try:
            DATA = json.load(f)
        except Exception as e:
            DATA = {}
            app.logger.error(f"Failed to parse {DATA_PATH}: {e}")

# ---------------------------
# Gemini Setup (env var)
# ---------------------------
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")  # set this in your environment
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-1.5-flash")

if HAS_GEMINI and GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)
    model = genai.GenerativeModel(GEMINI_MODEL)
else:
    model = None
    if not HAS_GEMINI:
        app.logger.warning("google.generativeai not installed. Gemini fallback disabled.")
    elif not GEMINI_API_KEY:
        app.logger.warning("GEMINI_API_KEY not set. Gemini fallback disabled.")

# ---------------------------
# Helper: search JSON with context
# ---------------------------
def search_json(query, max_results=6):
    """
    Search keys and string values in DATA for the query (case-insensitive).
    Returns a list of short plain-text snippets like:
    "Departments -> Computer Science, IT"
    """
    if not DATA or not query:
        return None

    q = str(query).strip().lower()
    results = []
    seen = set()

    def walk(obj, path=""):
        if len(results) >= max_results:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                key_path = f"{path}{k}" if path == "" else f"{path} -> {k}"
                # check key match
                if q in str(k).lower():
                    snippet = f"{key_path}: {summarize_value(v)}"
                    if snippet not in seen:
                        seen.add(snippet)
                        results.append(snippet)
                        if len(results) >= max_results:
                            return
                # check value match (for strings / numbers)
                if isinstance(v, (str, int, float)) and q in str(v).lower():
                    snippet = f"{key_path}: {str(v)}"
                    if snippet not in seen:
                        seen.add(snippet)
                        results.append(snippet)
                        if len(results) >= max_results:
                            return
                # if list or dict, continue walking
                walk(v, key_path)
                if len(results) >= max_results:
                    return
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                item_path = f"{path} -> [{i}]"
                # if item is a primitive
                if isinstance(item, (str, int, float)) and q in str(item).lower():
                    snippet = f"{path}: {item}"
                    if snippet not in seen:
                        seen.add(snippet)
                        results.append(snippet)
                        if len(results) >= max_results:
                            return
                else:
                    walk(item, item_path)
                    if len(results) >= max_results:
                        return

    def summarize_value(v):
        if isinstance(v, list):
            # join up to 6 primitive items, otherwise describe
            items = [str(x) for x in v if isinstance(x, (str, int, float))]
            if items:
                return ", ".join(items[:6]) + ("" if len(items) <= 6 else ", ...")
            return f"list ({len(v)} items)"
        elif isinstance(v, dict):
            # show keys
            keys = list(v.keys())[:6]
            return " | ".join(keys) + ("" if len(v.keys()) <= 6 else ", ...")
        else:
            return str(v)

    walk(DATA, "")
    return results if results else None

# ---------------------------
# Helper: ask Gemini (fallback)
# ---------------------------
def ask_gemini(user_question, json_snippets=None):
    """
    Ask Gemini to answer. We supply a short system prompt and, if available,
    relevant JSON snippets so Gemini can incorporate them.
    Returns a plain text answer (or an error message if Gemini is not configured).
    """
    if model is None:
        return "Sorry — AI backend (Gemini) is not configured. Set GEMINI_API_KEY in your environment to enable it."

    # Build a short instruction
    system_prompt = textwrap.dedent(
        """
        You are an assistant specialized in answering questions about MIT Muzaffarpur.
        Be friendly, concise and answer in plain text. If provided, use the JSON snippets
        as authoritative facts and cite them briefly in the answer.
        """
    ).strip()

    # attach JSON snippets (if any) so model can incorporate them
    snippet_text = ""
    if json_snippets:
        snippet_text = "\n\nJSON snippets (authoritative):\n" + "\n".join(f"- {s}" for s in json_snippets[:6])

    final_prompt = system_prompt + "\n\nUser question: " + user_question + snippet_text

    try:
        response = model.generate_content(final_prompt)
        # .text may be None depending on library; handle gracefully
        text = getattr(response, "text", None)
        if not text:
            # try other response fields
            text = str(response)
        return text.strip()
    except Exception as e:
        app.logger.error(f"Gemini request failed: {e}")
        return "Sorry — something went wrong contacting the AI backend."

# ---------------------------
# Main Chat Route (plain text replies)
# ---------------------------
@app.route("/chat", methods=["POST"])
def chat():
    payload = request.get_json(force=True, silent=True) or {}
    user_input = payload.get("message") or payload.get("q") or ""
    user_input = str(user_input).strip()

    if not user_input:
        return jsonify({"reply": "Please send a question in 'message' (plain text)."}), 400

    # First try JSON search
    json_result = search_json(user_input)
    if json_result:
        # Build a short readable plain-text reply using snippets
        reply_lines = ["Here’s what I found from MIT data:"]
        reply_lines += [f"{i+1}. {s}" for i, s in enumerate(json_result)]
        reply_lines.append("\nIf you want more details, ask for the specific item (e.g., 'tell me about hostel fees').")
        return jsonify({"reply": "\n".join(reply_lines)})

    # Fallback to Gemini (if available)
    ai_reply = ask_gemini(user_input, json_result)
    return jsonify({"reply": ai_reply})

# ---------------------------
# Simple info & health endpoints
# ---------------------------
@app.route("/")
def home():
    return render_template("index.html")


@app.route("/info")
def info():
    has_json = bool(DATA)
    has_ai = model is not None
    return jsonify({
        "json_loaded": has_json,
        "gemini_configured": has_ai,
        "gemini_model": GEMINI_MODEL if has_ai else None
    })

# ---------------------------
# Run Server
# ---------------------------
if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
