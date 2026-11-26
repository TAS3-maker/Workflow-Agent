# Voice-Controlled Smart Workflow Assistant

A Windows-first, local-first starter implementation of the project in the supplied specification. It listens for a wake phrase, transcribes speech locally, uses a local Ollama model to classify the request, and routes to weather, web search, allowlisted app launch/close, grounded desktop control, or an optional n8n webhook.

The microphone capture stream stays open for as long as the assistant runs, including while it speaks. If you start another command during a reply, it lowers the current reply, filters out speech matching that reply, captures your new command, and handles it in the same conversation context. The interrupted reply ends when the new command is captured; the assistant then responds to that command. Saying **“stop”** cancels the current reply and says “Stopping.” The generated speech WAV is temporary and deleted after playback; microphone audio stays in a short in-memory queue and is not saved as a recording. Echo filtering compares recognized microphone words with the current spoken reply; it reduces self-triggering but is not hardware acoustic echo cancellation.

The assistant is named Tusk and listens locally for “Hey Tusk.” After a reply, it listens for a follow-up command for `FOLLOWUP_TIMEOUT_SECONDS` (15 seconds by default). You can say “close calculator” or “click picture” during that window without repeating the wake phrase. The original “Hey Jarvis” wake model also remains available.

The first version does not permit arbitrary shell commands or arbitrary PC clicks. It can open allowlisted apps and request a normal close for Notepad, Calculator, and Camera. That keeps the voice interface useful while preventing a misunderstood sentence from becoming an unrestricted computer-control command. Actions that appear to send messages, place calls, delete data, or make payments require you to say **“confirm”** before the n8n request is sent.

## What each tool is for

| Tool | Role in this project | Where it runs |
|---|---|---|
| Python | Connects audio, intent parsing, and actions | This project |
| openWakeWord and Whisper | Wait for “Hey Tusk” and the configured model phrase | Locally on your PC |
| faster-whisper | Converts your speech into text | Locally on your PC; model downloads on first use |
| Ollama + Qwen3 4B | Converts the transcript into a small structured action | Locally on your PC |
| Ollama + Qwen3-VL 2B | Interprets the active app screenshot when the assistant needs to choose a screen action | Locally on your PC |
| Windows UI Automation (`pywinauto`) | Reads named controls and activates buttons or fields when the app exposes them | Locally on your PC |
| `mss` + Pillow + `pyautogui` | Captures only the foreground app and provides a coordinate fallback for controls UI Automation cannot expose | Locally on your PC |
| Tkinter overlay | Shows a click-through animated color border while the assistant records a spoken command | Locally on your PC |
| DuckDuckGo via `ddgs` | Finds search snippets for a spoken research question | Internet connection required |
| Open-Meteo | Supplies current weather without an API key | Internet connection required |
| n8n (optional) | Runs workflows you build for email, calendar, sheets, reminders, and other integrations | Your own n8n instance |
| sounddevice | Captures microphone audio | Locally on your PC |
| pyttsx3 | Generates each reply using an installed Windows voice; temporary WAV playback allows the assistant to lower its volume while you speak | Locally on your PC |
| `.env` | Holds settings and the optional private webhook URL | Local project folder; excluded from Git |

## Requirements

- Windows 10/11, microphone, and speakers or headphones.
- Python 3.10 or newer. Python 3.11 is a practical choice for audio and ML packages.
- Ollama for Windows and enough free disk space for the local LLM and speech model.
- Internet for initial model downloads, web search, weather, and n8n cloud integrations.

## Setup

1. Install Python 3.11 from the official Python installer. In the installer, enable **Add Python to PATH**. Open a new PowerShell window and check `py --version`.
2. Install Ollama for Windows from its official site. Open PowerShell and run:

   ```powershell
   ollama pull qwen3:4b-instruct
   ```

   Ollama normally stays available as a local service. If it is not running, open the Ollama application before starting the assistant.

3. Open PowerShell in this project folder and install the Python packages into an isolated environment:

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   python -m pip install -e .
   ```

   If PowerShell blocks activation, you can skip activation and use `.venv\Scripts\python.exe -m pip install -e .` instead. Avoid changing the machine-wide execution policy.

   If you already installed the earlier assistant version, run `python -m pip install -e .` again to add the desktop-control packages.

4. Create your settings file:

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```

   Set your default weather city. The included trigger model is `hey_jarvis`. The app also detects “Hey Tusk” using its local Whisper speech recognizer, so no custom wake-word model training is needed.

5. Start it:

   ```powershell
   .\start.ps1
   ```

   The first run may download speech recognition and wake-word assets. Windows may ask you to allow microphone access. Grant microphone access to the terminal/Python process in **Settings → Privacy & security → Microphone**. Leave the console open while it listens. Press **Ctrl+C** to stop.

6. Try **“Hey Tusk”**, wait for “I'm listening,” then say one request at a time, such as “What's the weather in Delhi?”, “Search for the latest NASA Artemis update,” or “Open Notepad.” The search result is based on search snippets, not a full-page research report.

## Optional n8n setup

1. Install Docker Desktop if you want to self-host n8n, then launch it and follow n8n's first-run setup. Docker Desktop and n8n are separate applications; this repository does not install or start them.
2. In n8n, create and activate a workflow with a **Webhook** node using `POST`. Add the service nodes you need after the webhook. Use a harmless action while learning.
3. Copy that webhook's production URL into `N8N_WEBHOOK_URL` in `.env`; restart the assistant. The assistant sends `workflow`, `query`, and `parameters` as JSON.
4. For Gmail, Calendar, Sheets, Telegram, or other services, connect credentials inside n8n. Follow each provider's sign-in and permissions flow yourself. Do not paste secrets into chat or source code.
5. Before enabling message, call, deletion, or payment flows, add an approval step inside n8n too. The local assistant's spoken confirmation is a simple gate and cannot guarantee that a workflow is harmless.

See [`n8n/README.md`](n8n/README.md) for the payload and workflow notes.

## Use the screen to control apps

For Notepad dictation, say “Open Notepad.” With the cursor in the document, say “Start typing Hello World” during the follow-up window. Jarvis inserts the transcript at the cursor using the Windows editor. If text is selected, the dictation replaces that selection and can be undone with Ctrl+Z.

Desktop control uses the active app window. It prefers named Windows UI Automation controls and uses a local vision model with screenshot coordinates only when those controls are unavailable. It inspects again after each small action and stops after six steps if it cannot confirm the result.

1. Confirm Ollama is version 0.12.7 or newer, then download the screen model:

   ```powershell
   ollama --version
   ollama pull qwen3-vl:2b
   ```

2. In `.env`, set `VISION_MODEL=qwen3-vl:2b` if it is not already there, then restart the assistant.
3. Focus the app you want to control. Say a task such as “click the capture button” or “type hello in the search box.” You can also open the camera and follow with “click picture”; the assistant keeps recent spoken turns as context.
4. The assistant may ask you to confirm before it clicks controls associated with sending, deleting, purchasing, publishing, or transferring. If it cannot identify one unique control, it asks instead of guessing.

The vision model and screenshot stay local through Ollama. Screenshots are captured only when a desktop-control command is being handled; they are sent to the configured local Ollama endpoint, not saved by this app. UI Automation is more reliable than coordinates, and some custom-drawn interfaces expose little or no control information. For those apps the screenshot fallback can still misidentify a control, so inspect consequential changes yourself.

## Add an app to the allowlist

The assistant only opens aliases listed in `ALLOWED_APPS`. Add one in `.env`, separated by semicolons, for example:

```dotenv
ALLOWED_APPS=notepad=notepad.exe;calculator=calc.exe;editor=C:\\Tools\\Editor.exe
```

Use an exact local executable path you trust. Restart the assistant after editing `.env`. Do not put command arguments or shell fragments in this setting.

## Start automatically when you sign in (manual)

The assistant is intentionally not registered as a background task by the installer. Once you are comfortable with it:

1. Press **Win+R**, type `taskschd.msc`, and press Enter.
2. Choose **Create Task**. Name it “Voice Workflow Assistant”.
3. On **Triggers**, choose **New… → At log on** and choose your account.
4. On **Actions**, choose **New… → Start a program**. Browse to this project's `start.ps1` and set **Add arguments** to `-NoProfile -ExecutionPolicy Bypass -File "C:\full\path\to\this\project\start.ps1"`.
5. Save the task. If Windows prompts for your account password, decide whether you want the task to run only while you are logged in; the microphone needs an interactive user session.
6. Start the task once from Task Scheduler and verify that the listening console appears and the microphone works. You can disable the task there if you no longer want it to launch.

## Limitations and privacy

- Voice audio is processed on your PC by openWakeWord and faster-whisper. The microphone stays active while the assistant runs; captured audio is kept briefly in memory and is not saved as a recording. Search snippets and weather requests use internet services. n8n receives the spoken workflow request if configured.
- Desktop screenshots are inspected locally by the configured Ollama vision model and are not written to disk by the assistant.
- Qwen3 4B uses CPU on the hardware described in the source PDF; allow time for replies and first-run downloads.
- The wake-word detector's built-in phrase may differ in sensitivity by microphone and room. Tune `WAKE_THRESHOLD` if it triggers too often or misses the phrase.
- Only English transcription is currently selected. Other languages need deliberate Whisper and intent-prompt configuration.
- App aliases are an allowlist. The project intentionally does not yet implement arbitrary clicking/typing, telephone calls, or direct SMS. Those require dedicated integrations and extra safety design.
- Speech recognition may mishear. Confirm important details in the connected n8n workflow before any consequential action.

## Project map

- `app.py`: application entry point.
- `assistant/config.py`: reads `.env` settings.
- `assistant/voice.py`: microphone, wake detection, transcription, and spoken replies.
- `assistant/intent.py`: asks Ollama for a validated, structured action.
- `assistant/actions.py`: allowlisted weather, search, app launch/close, and n8n actions.
- `assistant/computer.py`: foreground-window inspection, local vision planning, UI Automation actions, coordinate fallback, and post-action checks.
- `assistant/service.py`: joins the modules into the continuous listen/act/respond loop.
- `start.ps1`: launches the app from its virtual environment.
