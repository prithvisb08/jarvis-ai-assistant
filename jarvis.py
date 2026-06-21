import io
import time
import wave
import threading
import cv2
# pyrefly: ignore [missing-import]
import speech_recognition as sr
import subprocess
# pyrefly: ignore [missing-import]
import sounddevice as sd
# pyrefly: ignore [missing-import]
import numpy as np
# pyrefly: ignore [missing-import]
from groq import Groq
import psutil
import requests
import re
import math
import random
from datetime import datetime

# ── Configuration ──────────────────────────────────────────
GROQ_API_KEY = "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"

# ── Setup ───────────────────────────────────────────────────
client = Groq(api_key=GROQ_API_KEY)

# Global State
SYSTEM_PROMPT = (
    "You are Jarvis, Tony Stark's highly advanced AI assistant from Iron Man. "
    "Speak in a calm, confident, slightly witty British tone. Keep responses concise (2-3 sentences max). "
    "Address the user as 'Sir' occasionally. You have real-time access to the user's system data — "
    "when system info is provided, use the EXACT numbers given, never make up data."
)
chat_history = [{"role": "system", "content": SYSTEM_PROMPT}]
current_volume = 0.0
jarvis_status = "STANDBY"  # STANDBY, LISTENING, THINKING, SPEAKING

recognizer = sr.Recognizer()


# ── Helper: Get real device stats ───────────────────────────
def get_system_stats():
    """Get real system stats from this Mac."""
    cpu = psutil.cpu_percent(interval=0)
    ram = psutil.virtual_memory().percent
    battery = psutil.sensors_battery()
    batt_pct = battery.percent if battery else -1
    charging = battery.power_plugged if battery else False
    return {
        "cpu": cpu,
        "ram": ram,
        "battery": batt_pct,
        "charging": charging,
    }


# ── Helper: Weather & News ──────────────────────────────────
def get_weather_and_news():
    """Fetch current weather for Bhopal and a random top news headline."""
    try:
        weather_url = "https://api.open-meteo.com/v1/forecast?latitude=23.2599&longitude=77.4126&current_weather=true"
        w = requests.get(weather_url, timeout=5).json()
        temp = w['current_weather']['temperature']
        weather_text = f"Current temperature in Bhopal is {temp} degrees Celsius."
    except Exception:
        weather_text = "Weather data is currently unavailable, Sir."

    try:
        r = requests.get('https://feeds.bbci.co.uk/news/rss.xml', timeout=5)
        titles = re.findall(r'<title><!\[CDATA\[(.*?)\]\]></title>', r.text)
        if not titles:
            titles = re.findall(r'<title>(.*?)</title>', r.text)
        # Filter out generic titles and pick a random headline
        headlines = [t for t in titles if t not in ("BBC News",)]
        headline = random.choice(headlines) if headlines else "No headlines available."
        news_text = f"Top headline: {headline}"
    except Exception:
        news_text = "News feed is currently offline."

    return f"{weather_text} {news_text}"


# ── Helper: Speak ───────────────────────────────────────────
def speak(text):
    """Convert text to speech with status tracking."""
    global jarvis_status
    jarvis_status = "SPEAKING"
    print(f"Jarvis: {text}")
    subprocess.run(["say", "-r", "180", "-v", "Daniel", text])
    jarvis_status = "STANDBY"


# ── Helper: Listen ──────────────────────────────────────────
def listen(duration=6, samplerate=16000):
    """Record from microphone and return recognised text."""
    global current_volume, jarvis_status
    jarvis_status = "LISTENING"
    print("Listening... (speak now)")
    try:
        audio_array = sd.rec(
            int(duration * samplerate),
            samplerate=samplerate,
            channels=1,
            dtype="int16"
        )
        sd.wait()

        rms = np.sqrt(np.mean(audio_array.astype(float)**2))
        current_volume = min(100, int((rms / 32768.0) * 1000))

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(samplerate)
            wf.writeframes(audio_array.tobytes())
        buf.seek(0)

        with sr.AudioFile(buf) as source:
            audio = recognizer.record(source)

        text = recognizer.recognize_google(audio)
        print(f"You: {text}")
        jarvis_status = "STANDBY"
        return text.lower()

    except sr.UnknownValueError:
        jarvis_status = "STANDBY"
        return ""
    except sr.RequestError as e:
        jarvis_status = "STANDBY"
        speak(f"Speech recognition error: {e}")
        return ""
    except Exception as e:
        jarvis_status = "STANDBY"
        print(f"[listen error] {e}")
        return ""


# ── Helper: Ask Groq (with real device data injection) ──────
def ask_groq(prompt, retries=2):
    """Send prompt to Groq with real system data injected for accuracy."""
    global chat_history, jarvis_status
    jarvis_status = "THINKING"

    # Check if user is asking about system/battery/cpu/ram
    system_keywords = ["battery", "cpu", "ram", "memory", "system", "charge", "percent", "storage", "disk"]
    if any(kw in prompt.lower() for kw in system_keywords):
        stats = get_system_stats()
        data_inject = (
            f"\n[REAL-TIME SYSTEM DATA — use these exact numbers]\n"
            f"CPU Usage: {stats['cpu']}%\n"
            f"RAM Usage: {stats['ram']}%\n"
            f"Battery: {stats['battery']}%\n"
            f"Charging: {'Yes' if stats['charging'] else 'No'}\n"
        )
        prompt = prompt + data_inject

    chat_history.append({"role": "user", "content": prompt})

    for attempt in range(retries + 1):
        try:
            response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                max_tokens=256,
                messages=chat_history
            )
            reply = response.choices[0].message.content
            chat_history.append({"role": "assistant", "content": reply})
            if len(chat_history) > 21:
                chat_history = [chat_history[0]] + chat_history[-20:]
            jarvis_status = "STANDBY"
            return reply
        except Exception as e:
            err = str(e)
            if "429" in err and attempt < retries:
                time.sleep(30)
            else:
                chat_history.pop()
                jarvis_status = "STANDBY"
                return f"Apologies Sir, I encountered an error: {e}"


is_running = True


# ── UI Drawing Helpers ──────────────────────────────────────
def draw_hud_overlay(frame, authenticated, faces, frame_count):
    """Draw the full Iron Man HUD overlay on the frame."""
    h, w, _ = frame.shape
    t = time.time()

    # 1. Dark blue-ish tint for that HUD feel
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, h), (15, 10, 5), -1)
    cv2.addWeighted(overlay, 0.35, frame, 0.65, 0, frame)

    # 2. Scan lines effect (subtle)
    for y_line in range(0, h, 4):
        cv2.line(frame, (0, y_line), (w, y_line), (0, 0, 0), 1)

    # 3. Top bar — "JARVIS" branding + date/time
    now = datetime.now()
    time_str = now.strftime("%H:%M:%S")
    date_str = now.strftime("%d %b %Y")
    cv2.putText(frame, "J.A.R.V.I.S", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 0), 2, cv2.LINE_AA)
    cv2.putText(frame, f"v3.5.1", (175, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (100, 100, 100), 1, cv2.LINE_AA)
    cv2.putText(frame, time_str, (w - 160, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(frame, date_str, (w - 160, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 200, 200), 1, cv2.LINE_AA)

    # 4. Horizontal separator lines
    cv2.line(frame, (0, 65), (w, 65), (0, 100, 100), 1)
    cv2.line(frame, (0, h - 80), (w, h - 80), (0, 100, 100), 1)

    # 5. System Status (real data from psutil)
    try:
        stats = get_system_stats()
        y_start = 90
        labels = [
            (f"CPU", stats['cpu']),
            (f"RAM", stats['ram']),
            (f"BAT", stats['battery']),
        ]
        for i, (label, val) in enumerate(labels):
            x_pos = 10
            y_pos = y_start + i * 30
            # Label
            cv2.putText(frame, f"{label}:", (x_pos, y_pos), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 180, 180), 1, cv2.LINE_AA)
            # Bar background
            cv2.rectangle(frame, (x_pos + 45, y_pos - 12), (x_pos + 185, y_pos + 2), (30, 30, 30), -1)
            # Bar fill
            bar_w = int(140 * (val / 100.0))
            bar_color = (0, 255, 100) if val < 70 else (0, 200, 255) if val < 90 else (0, 80, 255)
            cv2.rectangle(frame, (x_pos + 45, y_pos - 12), (x_pos + 45 + bar_w, y_pos + 2), bar_color, -1)
            # Percentage text
            cv2.putText(frame, f"{val:.0f}%", (x_pos + 190, y_pos), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1, cv2.LINE_AA)

        # Charging indicator
        if stats['charging']:
            cv2.putText(frame, "[CHARGING]", (10, y_start + 90), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1, cv2.LINE_AA)
    except Exception:
        pass

    # 6. Status indicator (bottom-left)
    status_colors = {
        "STANDBY": (100, 100, 100),
        "LISTENING": (0, 255, 255),
        "THINKING": (0, 165, 255),
        "SPEAKING": (0, 255, 0),
    }
    status_col = status_colors.get(jarvis_status, (100, 100, 100))
    # Blinking dot
    if frame_count % 30 < 20 or jarvis_status != "STANDBY":
        cv2.circle(frame, (20, h - 60), 6, status_col, -1, cv2.LINE_AA)
    cv2.putText(frame, jarvis_status, (35, h - 55), cv2.FONT_HERSHEY_SIMPLEX, 0.5, status_col, 1, cv2.LINE_AA)

    # 7. Futuristic face targeting crosshairs
    for (fx, fy, fw, fh) in faces:
        color = (0, 255, 255)  # Cyan
        thickness = 2
        length = int(min(fw, fh) * 0.25)

        # Corner brackets
        cv2.line(frame, (fx, fy), (fx + length, fy), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (fx, fy), (fx, fy + length), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (fx + fw, fy), (fx + fw - length, fy), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (fx + fw, fy), (fx + fw, fy + length), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (fx, fy + fh), (fx + length, fy + fh), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (fx, fy + fh), (fx, fy + fh - length), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (fx + fw, fy + fh), (fx + fw - length, fy + fh), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (fx + fw, fy + fh), (fx + fw, fy + fh - length), color, thickness, cv2.LINE_AA)

        # Center crosshair
        cx, cy = fx + fw // 2, fy + fh // 2
        cv2.line(frame, (cx - 10, cy), (cx + 10, cy), color, 1, cv2.LINE_AA)
        cv2.line(frame, (cx, cy - 10), (cx, cy + 10), color, 1, cv2.LINE_AA)

        # Rotating arc around face
        angle = (t * 60) % 360
        axes = (fw // 2 + 10, fh // 2 + 10)
        cv2.ellipse(frame, (cx, cy), axes, angle, 0, 60, color, 2, cv2.LINE_AA)
        cv2.ellipse(frame, (cx, cy), axes, angle + 180, 0, 60, color, 2, cv2.LINE_AA)

        # Label
        label = "PRITHVI — AUTHORIZED" if authenticated else "SCANNING..."
        cv2.putText(frame, label, (fx, fy - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

    # 8. Audio Visualizer (bottom center) — multi-ring pulsing
    center_x, center_y = w // 2, h - 40
    pulse = math.sin(t * 4) * 8
    r1 = int(15 + pulse)
    r2 = int(25 + pulse + current_volume * 0.5)
    r3 = int(35 + pulse + current_volume)
    cv2.circle(frame, (center_x, center_y), max(r1, 5), (200, 200, 0), 1, cv2.LINE_AA)
    cv2.circle(frame, (center_x, center_y), max(r2, 10), (0, 255, 255), 1, cv2.LINE_AA)
    cv2.circle(frame, (center_x, center_y), max(r3, 15), (0, 200, 200), 1, cv2.LINE_AA)

    # Rotating arcs around voice circle
    arc_angle = (t * 90) % 360
    cv2.ellipse(frame, (center_x, center_y), (r3 + 5, r3 + 5), arc_angle, 0, 45, (0, 255, 255), 2, cv2.LINE_AA)
    cv2.ellipse(frame, (center_x, center_y), (r3 + 5, r3 + 5), arc_angle + 180, 0, 45, (0, 255, 255), 2, cv2.LINE_AA)

    cv2.putText(frame, "VOICE", (center_x - 22, center_y + r3 + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (150, 150, 150), 1, cv2.LINE_AA)

    # 9. Corner decorations (Iron Man HUD corners)
    corner_len = 40
    corner_col = (0, 180, 180)
    # Top-right
    cv2.line(frame, (w - 10, 70), (w - 10, 70 + corner_len), corner_col, 2, cv2.LINE_AA)
    cv2.line(frame, (w - 10, 70), (w - 10 - corner_len, 70), corner_col, 2, cv2.LINE_AA)
    # Bottom-right
    cv2.line(frame, (w - 10, h - 85), (w - 10, h - 85 - corner_len), corner_col, 2, cv2.LINE_AA)
    cv2.line(frame, (w - 10, h - 85), (w - 10 - corner_len, h - 85), corner_col, 2, cv2.LINE_AA)

    return frame


# ── Authentication ──────────────────────────────────────────
def authentication_display(frame):
    """Show access denied overlay before authentication."""
    h, w, _ = frame.shape
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, h), (0, 0, 30), -1)
    cv2.addWeighted(overlay, 0.6, frame, 0.4, 0, frame)

    cv2.putText(frame, "ACCESS DENIED", (w // 2 - 140, h // 2 - 20),
                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3, cv2.LINE_AA)
    cv2.putText(frame, "Scanning for authorized user...", (w // 2 - 155, h // 2 + 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 100, 255), 1, cv2.LINE_AA)
    return frame


# ── Main voice loop ─────────────────────────────────────────
def main():
    global is_running
    speak("Good evening, Sir. All systems are coming online.")

    info = get_weather_and_news()
    speak(f"Status report: {info}. How may I assist you?")

    while is_running:
        user_input = listen()

        if not is_running:
            break

        if not user_input:
            print("(Nothing detected, listening again...)")
            continue

        # Exit commands
        if any(word in user_input for word in ["exit", "quit", "goodbye", "bye", "shutdown"]):
            speak("Powering down. Goodbye, Sir.")
            is_running = False
            break

        # App Automation
        if user_input.startswith("open "):
            app_name = user_input.replace("open ", "").strip()
            speak(f"Opening {app_name} for you, Sir.")
            subprocess.run(["open", "-a", app_name])
            continue

        # Ask Groq (with real device data auto-injected)
        response = ask_groq(user_input)
        speak(response)


# ── Main entry ──────────────────────────────────────────────
if __name__ == "__main__":
    assistant_thread = threading.Thread(target=main, daemon=True)
    assistant_thread.start()

    # OpenCV UI on main thread
    cap = cv2.VideoCapture(0)
    face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')

    cv2.namedWindow('Jarvis UI', cv2.WINDOW_NORMAL)
    authenticated = False
    frame_count = 0

    while is_running:
        ret, frame = cap.read()
        if not ret:
            continue

        frame_count += 1

        # Face detection
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.3, minNeighbors=5)

        # Authentication trigger
        if len(faces) > 0 and not authenticated:
            authenticated = True
            threading.Thread(
                target=speak,
                args=("Welcome back, Sir. Identity confirmed. All systems are at your disposal.",),
                daemon=True
            ).start()

        # Draw UI
        if not authenticated:
            frame = authentication_display(frame)
        else:
            frame = draw_hud_overlay(frame, authenticated, faces, frame_count)

        cv2.imshow('Jarvis UI', frame)

        if cv2.waitKey(25) & 0xFF == ord('q'):
            is_running = False
            break

    cap.release()
    cv2.destroyAllWindows()