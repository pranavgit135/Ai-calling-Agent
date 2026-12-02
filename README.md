# Geo Softech Local AI Calling Agent

## Phase 2 voice engine

Indic-Speak and AI4Bharat Indic Parler-TTS were checked and are **not installed**. Indic-Speak is a 3.78 billion parameter bfloat16 model, about 7.6 GB of weights before its audio decoder. Indic Parler-TTS is a 938 million parameter float32 checkpoint, about 3.8 GB, and CPU runs of it have been reported to use much more memory than the file. Either one would compete with Windows, Whisper, and Ollama on an 8 GB PC. The paid Indic-Speak API is not used.

The speaking engine that actually runs is **Windows System.Speech**. It speaks with a voice installed on this PC and reports that voice’s gender only when Windows provides it. Hindi and Marathi play through the browser’s SpeechSynthesis API when Windows has no matching voice. Those browser voices are not AI4Bharat voices.

No extra Python package is required for this voice path. Start the app the same way as Phase 1, then use **Test Voice** on the page. `GET /voices`, `GET /tts/status`, and `POST /tts/test` are the new endpoints. `/chat` is unchanged.

Local prototype of an outbound sales call for **Geo Softech Development Company**. The prospect speaks into the computer microphone. Faster-Whisper transcribes the audio on the CPU. Ollama, running on this PC, writes the reply. Windows speaks the reply when a matching voice is installed, and Chrome speaks it otherwise.

Nothing is sent to a paid AI API or a telephone network. The app listens only on `127.0.0.1`.

## What you need

- Windows 11
- Python 3.11 or 3.12
- Google Chrome
- [Ollama for Windows](https://ollama.com/download/windows)
- The local model `qwen2.5:1.5b`
- About 8 GB RAM. Close extra apps before a call. There is no GPU requirement.

This project was checked on Python 3.12 because Python 3.11 was not installed on the development machine. The code uses the 3.11 language level.

## 1. Create the virtual environment

Open PowerShell in this folder.

```powershell
cd C:\Users\hp\Desktop\AI-calling-agent
py -3.11 -m venv .venv
```

If Windows says Python 3.11 is not installed, see which versions you have:

```powershell
py -0p
```

Then create the environment with the installed 3.11 or 3.12, for example:

```powershell
py -3.12 -m venv .venv
```

Do not use the Microsoft Store alias named `python` from `WindowsApps`. It is not a real interpreter.

## 2. Activate the virtual environment

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

The prompt should start with `(.venv)`. If activation is blocked, you can skip it and call `.\.venv\Scripts\python.exe` in the later commands.

## 3. Install dependencies

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 4. Install Ollama

Download the Windows installer from [https://ollama.com/download/windows](https://ollama.com/download/windows) and run it.

Or, if winget is available:

```powershell
winget install --id Ollama.Ollama -e
```

Close and reopen PowerShell so `ollama` is on the path. If Windows Firewall asks, allow Ollama on private networks only. Do not forward port `11434` to the internet.

## 5. Download the conversation model

The app does not download this model for you.

```powershell
ollama pull qwen2.5:1.5b
```

## 6. Start Ollama

The Windows Ollama app often starts its API in the background. Check it:

```powershell
ollama list
```

You should see `qwen2.5:1.5b`. If commands fail with a connection error, start the server yourself:

```powershell
ollama serve
```

Leave that window open. If it says the address is already in use, Ollama is already running.

## 7. Start the calling agent

Open a second PowerShell window.

```powershell
cd C:\Users\hp\Desktop\AI-calling-agent
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python main.py
```

Leave this window open. The app listens on this computer only:

```text
http://127.0.0.1:8000
```

Do not run Uvicorn with `--host 0.0.0.0`.

## 8. Open it in Chrome

Open Chrome and go to:

```text
http://127.0.0.1:8000
```

Allow the microphone when Chrome asks. Use `127.0.0.1`, not a LAN address. Chrome only shares the microphone with a local address it treats as safe.

The header is the live status. It asks Ollama whether it is running and whether `qwen2.5:1.5b` is installed. It is not a fixed “healthy” message.

## 9. Make a test call

1. Choose the opening language: English, Hindi, or Marathi.
2. Choose **Automatic (match detected language)**, or pick a voice from the list.
3. Click **Start Call**. The assistant introduces itself as an AI assistant. It does not pretend to be a person.
4. Click **Start Speaking**, talk, then click **Stop Recording**. Recording also stops after 30 seconds.
5. Wait through **Processing speech** and **Generating response**. The first transcription downloads the Whisper `base` model (about 150 MB) and can take several minutes.
6. Read the transcript and the reply. Chrome then speaks the reply.

Click **Reset Conversation** before starting a new call. Refreshing the page also starts a new session id. Memory from the previous id stays in the server process until that id is reset or the server stops.

## Hindi, Marathi, and English

Speak one language per turn, in a full sentence, close to the microphone.

- English: “I need a website for my shop.”
- Hindi: “मुझे अपनी दुकान के लिए एक वेबसाइट चाहिए।”
- Marathi: “मला माझ्या दुकानासाठी एक वेबसाइट हवी आहे.”

Your bubble shows the detected language, its code (`en`, `hi`, or `mr`), and the detection confidence. The assistant is instructed to answer in that language.

To switch language, keep the same call and speak the next turn in the other language. The new bubble should show the new language, and the reply should follow it.

The opening language only affects the first greeting. Later turns follow the detected speech.

## How to verify language detection

1. Start a call and speak a clear sentence in one language.
2. Confirm the label under your message. A confident English sentence should show `English · en`, Hindi should show `Hindi · hi`, and Marathi should show `Marathi · mr`.
3. If the recording is too quiet or too short, the page says the speech was unclear instead of inventing a language.
4. Whisper sometimes confuses Hindi and Marathi. If the label is wrong, say a longer sentence and try again. The app reports the detected language; it does not silently correct it.

## How to test conversation memory

1. After the greeting, say: “My name is Anita and I need a website.”
2. On the next turn, ask: “What is my name?”
3. The reply should use Anita. The assistant should not introduce itself again.
4. Click **Reset Conversation**.
5. Start a new call and ask “What is my name?” The new call should not know Anita.
6. The session code under the controls changes when you reset. Each code has its own history.

The server keeps only the latest 10 messages for each call, and only the latest 20 calls.

## Optional API check

PowerShell’s `curl` alias is `Invoke-WebRequest`. Use `curl.exe` when you need to upload audio.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

```powershell
Invoke-RestMethod http://127.0.0.1:8000/reset -Method Post -ContentType "application/json" -Body '{"conversation_id":"demo12345"}'
```

## Troubleshooting

**`py -3.11` says no Python runtime was found.**  
Run `py -0p` and create the virtual environment with an installed 3.11 or 3.12.

**`python` opens the Microsoft Store.**  
Use `.\.venv\Scripts\python.exe` after the virtual environment exists.

**Activation script will not run.**  
Run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that same window, then activate again.

**Header says Ollama offline.**  
Install Ollama, reopen PowerShell, and run `ollama serve`. In another window, run `ollama list`.

**Header says Model missing.**  
Run `ollama pull qwen2.5:1.5b`. The names must match, including the `:1.5b` tag.

**The AI took too long.**  
The 1.5B model is running on CPU. Close other programs and ask a shorter question. Generation gives up after 90 seconds.

**Microphone permission was denied.**  
Click the lock icon in Chrome’s address bar, allow the microphone, and reload `http://127.0.0.1:8000`.

**No speech was recorded.**  
Speak for at least half a second after **Start Speaking**, then press **Stop Recording**. Check that the correct microphone is selected in Windows sound settings.

**Speech model could not be downloaded.**  
The first call needs internet access to download Whisper `base` into the Hugging Face cache. Later calls can work offline. If Windows blocks the download, allow Python through the firewall once.

**Port 8000 is already in use.**  
Stop the other program, or change `PORT` in `config.py`. Keep `HOST` as `127.0.0.1`.

**Hindi or Marathi plays in an English voice.**  
Chrome can only use voices Windows has installed. Open Settings, then Time & language, then Language & region. Add Hindi and Marathi, including their speech packs. Come back to the page and open the voice list again. If no `hi-IN` or `mr-IN` voice exists, the page says so and uses the default voice. Recognition can still detect those languages without a matching voice.

**A voice is not marked male or female.**  
The browser usually does not provide gender. The page labels gender only when the voice name or the browser says male or female.

**The computer becomes slow.**  
Whisper `base` and `qwen2.5:1.5b` stay in memory after the first use. That is expected. Do not switch this project to a larger model on an 8 GB PC.

## Project layout

```text
AI-calling-agent/
├── main.py
├── config.py
├── requirements.txt
├── README.md
├── .gitignore
├── static/
│   ├── index.html
│   ├── style.css
│   └── app.js
├── services/
│   ├── __init__.py
│   ├── errors.py
│   ├── speech_service.py
│   └── ai_service.py
└── temp/
```

`services/errors.py` holds the messages that are safe to show in the browser. Stack traces stay in the PowerShell window.

## Later additions

The current split is ready for later work. None of this is included now.

- Indian-language speech, such as AI4Bharat Indic Parler-TTS, can be a new `services/tts_service.py`. The page uses the browser’s SpeechSynthesis API today.
- Dedicated male and female Hindi, Marathi, and English voices can replace the browser voice list once a local voice library is installed.
- Streaming audio, interruptions, and turn-taking can wrap the same speech and conversation services.
- Exotel or another SIP provider can be a separate telephony service. Do not expose this prototype to the public internet while adding it.
- Campaigns, leads, recordings, and summaries can replace the in-memory history in `services/ai_service.py` with MongoDB.

## Known limits

- This is a laptop rehearsal, not a phone call. It does not dial anyone.
- Replies come from `qwen2.5:1.5b`. On CPU it is slow, and it can mix languages or forget a detail. It is instructed not to invent prices or pretend to be human, but a model this small can still slip.
- Whisper `base` is the small multilingual model. It can confuse Hindi and Marathi.
- Speech playback depends on voices already installed in Windows and Chrome. This project does not include a Hindi, Marathi, or English text-to-speech model.
- Most Windows voices do not state a gender. The page will not guess.
- Recording uses the browser’s ScriptProcessor node, which Chrome still supports.
- Only one recording is processed at a time.
- Conversation memory is stored in the server process. Stopping `python main.py` clears it.
- The first speech request downloads Whisper `base` if it is not already cached. No larger speech model is downloaded.
