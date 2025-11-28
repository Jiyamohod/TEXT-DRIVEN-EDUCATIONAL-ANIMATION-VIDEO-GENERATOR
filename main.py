import os
import json
import re
import sys
import time
import subprocess
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import google.generativeai as genai
from dotenv import load_dotenv

# 1. Setup
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

class UserRequest(BaseModel):
    description: str

# 2. PROMPTS
SYSTEM_PROMPT = """
You are a Manim Animation Expert (v0.19.0).
Output JSON with keys: "scene_logic" and "manim_code".

### CRITICAL RULES
1. **CLASS NAME:** Must be 'class GenScene(Scene):' (or ThreeDScene).
2. **IMPORTS:** Always 'from manim import *' and 'import numpy as np'.
3. **NO .lines:** Polygons do not have .lines. Use get_vertices().
4. **NO VGroup(None):** Check variables before grouping.
5. **RAW STRINGS:** Use r"..." for MathTex.
6. **NO PYRAMID CLASS:** Use Cone or Polyhedron.

### EXAMPLE
class GenScene(Scene):
    def construct(self):
        c = Circle()
        self.play(Create(c))
"""

FIX_PROMPT_TEMPLATE = """
Fix the Manim code based on this error log.

### BAD CODE:
{bad_code}

### ERROR:
{error_log}

### INSTRUCTIONS:
1. Fix the error.
2. Return JSON: {{"scene_logic": [], "manim_code": "..."}}
"""

# 3. HELPERS
def clean_json_response(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Try to find { ... }
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except:
                pass
    raise ValueError("Failed to extract valid JSON from AI response")

def extract_code(data):
    # === FIX: Handle List vs Dict ===
    if isinstance(data, list):
        if len(data) > 0:
            data = data[0] # Take first item
        else:
            data = {} 
            
    # Now safely get the code
    code = data.get("manim_code", "")
    
    # Cleanup
    code = re.sub(r"```python\n?", "", code)
    code = re.sub(r"```", "", code)
    if "from manim import *" not in code:
        code = "from manim import *\n" + code
    if "import numpy" not in code:
        code = "import numpy as np\n" + code
    return code, data.get("scene_logic", ["Logic provided in video"])

def generate_fallback_script(error_message):
    """Generates a safe, simple video script when AI fails."""
    clean_msg = error_message.replace('"', "'").replace("\n", " ")[:50]
    return f"""
from manim import *

class GenScene(Scene):
    def construct(self):
        # Fallback Error Scene
        banner = Rectangle(height=3, width=8, fill_color=RED, fill_opacity=0.2, color=RED)
        title = Text("System Notification", color=RED).move_to(UP)
        msg = Text(r"{clean_msg}...", font_size=24).next_to(title, DOWN)
        
        self.play(FadeIn(banner), Write(title))
        self.play(Write(msg))
        self.wait(2)
"""

@app.post("/generate")
async def generate_animation(request: UserRequest):
    max_retries = 3
    current_code = ""
    last_error = ""
    logic = []
    process = None 
    
    api_success = False 
    MODEL_NAME = 'gemini-2.5-flash'

    for attempt in range(max_retries):
        try:
            print(f"--- Attempt {attempt + 1}/{max_retries} ---")
            
            model = genai.GenerativeModel(MODEL_NAME, generation_config={"response_mime_type": "application/json"})
            
            # --- STEP A: GET CODE ---
            try:
                if not api_success:
                    response = model.generate_content(SYSTEM_PROMPT + "\nUSER REQUEST: " + request.description)
                else:
                    print("Asking AI to fix Manim crash...")
                    prompt = FIX_PROMPT_TEMPLATE.format(bad_code=current_code, error_log=last_error[-800:])
                    response = model.generate_content(prompt)

                # Parse
                data = clean_json_response(response.text)
                # Use updated extract_code
                current_code, logic = extract_code(data)
                
                if not current_code.strip():
                    raise ValueError("AI returned empty code")

                api_success = True 

            except Exception as api_err:
                print(f"API Error: {api_err}")
                if "429" in str(api_err):
                    wait_time = 15 * (attempt + 1)
                    print(f"Rate Limit Hit. Cooling down for {wait_time}s...")
                    time.sleep(wait_time)
                else:
                    time.sleep(2)
                continue 

            # --- STEP B: RENDER CODE ---
            with open("generated_scene.py", "w", encoding="utf-8") as f:
                f.write(current_code)

            print("Rendering with Manim...")
            process = subprocess.run(
                [sys.executable, "-m", "manim", "-ql", "-o", "final_video.mp4", "generated_scene.py", "GenScene"],
                capture_output=True,
                text=True,
                encoding="utf-8"
            )

            if process.returncode == 0:
                print(">>> SUCCESS! Video rendered.")
                break 
            
            last_error = process.stderr + "\n" + process.stdout
            print(f"Render failed. Error: {last_error.splitlines()[-1] if last_error else 'Unknown'}")
            time.sleep(5)

        except Exception as e:
            print(f"Loop Exception: {e}")

    # === 3. EMERGENCY FALLBACK ===
    video_path = "media/videos/generated_scene/480p15/final_video.mp4"
    
    if not os.path.exists(video_path) or (process is None) or (process.returncode != 0):
        print(">>> Rendering Fallback Video.")
        msg = "API Rate Limit Reached" if not api_success else "Rendering Failed"
        
        fallback_code = generate_fallback_script(msg)
        with open("generated_scene.py", "w", encoding="utf-8") as f:
            f.write(fallback_code)
            
        subprocess.run(
            [sys.executable, "-m", "manim", "-ql", "-o", "final_video.mp4", "generated_scene.py", "GenScene"],
            capture_output=True
        )
        current_code = fallback_code
        logic = ["Error: Could not generate animation.", "Showing fallback error message."]

    return {
        "videoUrl": "http://localhost:8000/video",
        "sceneLogic": logic,
        "generatedCode": current_code
    }

@app.get("/video")
def get_video():
    video_path = "media/videos/generated_scene/480p15/final_video.mp4"
    if os.path.exists(video_path):
        return FileResponse(video_path)
    return {"error": "Video not found"}