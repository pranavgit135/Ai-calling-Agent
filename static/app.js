const STATUS_LABELS = {
  ready: "Ready",
  listening: "Listening",
  processing: "Processing speech",
  generating: "Generating response",
  speaking: "Speaking",
  error: "Error",
};

const LANGUAGE_NAMES = { en: "English", hi: "Hindi", mr: "Marathi" };
const BCP47 = { en: "en-IN", hi: "hi-IN", mr: "mr-IN" };

const startCallButton = document.getElementById("startCall");
const startSpeakingButton = document.getElementById("startSpeaking");
const stopRecordingButton = document.getElementById("stopRecording");
const resetButton = document.getElementById("resetConversation");
const openingLanguage = document.getElementById("openingLanguage");
const voiceSelect = document.getElementById("voiceSelect");
const genderFilter = document.getElementById("genderFilter");
const voiceNote = document.getElementById("voiceNote");
const statusLamp = document.getElementById("statusLamp");
const statusText = document.getElementById("statusText");
const processingHint = document.getElementById("processingHint");
const errorBanner = document.getElementById("errorBanner");
const messages = document.getElementById("messages");
const emptyState = document.getElementById("emptyState");
const conversationMeta = document.getElementById("conversationMeta");
const chipBackend = document.getElementById("chipBackend");
const chipOllama = document.getElementById("chipOllama");
const chipWhisper = document.getElementById("chipWhisper");
const systemMessage = document.getElementById("systemMessage");

let conversationId = createId();
let callStarted = false;
let callStatus = "ready";
let epoch = 0;
let speakToken = 0;
let recorder = null;
let autoStopTimer = null;
let elapsedTimer = null;
let activeController = null;
let whisperStatus = "not_loaded";

document.addEventListener("DOMContentLoaded", init);

function init() {
  renderMeta();
  renderVoices();
  if (window.speechSynthesis) {
    window.speechSynthesis.onvoiceschanged = renderVoices;
    window.speechSynthesis.addEventListener("voiceschanged", renderVoices);
  }
  startCallButton.addEventListener("click", startCall);
  startSpeakingButton.addEventListener("click", startSpeaking);
  stopRecordingButton.addEventListener("click", () => stopAndSend());
  resetButton.addEventListener("click", resetConversation);
  genderFilter.addEventListener("change", () => {
    renderVoices();
    const gender = genderFilter.value;
    if (gender === "all") {
      showVoiceNote("");
      return;
    }
    const matches = availableVoices().filter((voice) => voiceGender(voice) === gender);
    if (!matches.length) {
      showVoiceNote(`No installed voice clearly identifies as ${gender}. Gender is shown only when the browser or the voice name says so.`);
    } else {
      showVoiceNote("");
    }
  });
  voiceSelect.addEventListener("change", () => showVoiceNote(""));
  updateButtons();
  refreshHealth();
  window.setInterval(refreshHealth, 15000);
}

function createId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID().replace(/-/g, "");
  }
  return `call${Date.now().toString(16)}${Math.random().toString(16).slice(2, 10)}`;
}

function renderMeta() {
  conversationMeta.textContent = `Session ${conversationId.slice(0, 8)}`;
}

function setChip(element, text, state) {
  element.textContent = text;
  element.dataset.state = state;
}

async function refreshHealth() {
  try {
    const response = await fetch("/health", { cache: "no-store" });
    if (!response.ok) throw new Error("health failed");
    const data = await response.json();
    whisperStatus = data.whisper_status || "not_loaded";
    setChip(chipBackend, "Backend online", "ok");
    if (!data.ollama_reachable) setChip(chipOllama, "Ollama offline", "bad");
    else if (!data.model_ready) setChip(chipOllama, "Model missing", "warn");
    else setChip(chipOllama, "Ollama online", "ok");
    const whisperLabels = {
      not_loaded: ["Speech model idle", "idle"],
      loading: ["Speech model loading", "warn"],
      loaded: ["Speech model ready", "ok"],
      error: ["Speech model unavailable", "bad"],
    };
    const whisper = whisperLabels[whisperStatus] || ["Speech model unknown", "warn"];
    setChip(chipWhisper, whisper[0], whisper[1]);
    systemMessage.textContent = data.message || "Local status updated.";
    chipOllama.title = data.message || "";
    chipWhisper.title = data.whisper_message || `${data.whisper_model || "base"} on ${data.whisper_device || "cpu"}`;
  } catch (_error) {
    setChip(chipBackend, "Backend offline", "bad");
    setChip(chipOllama, "Ollama unknown", "idle");
    setChip(chipWhisper, "Speech model unknown", "idle");
    systemMessage.textContent = "The local server is not available.";
  }
}

function setCallStatus(status, message) {
  callStatus = status;
  statusText.textContent = STATUS_LABELS[status] || status;
  statusLamp.className = `lamp ${status}`;
  processingHint.hidden = !(status === "processing" && whisperStatus !== "loaded");
  if (status === "error" && message) {
    errorBanner.hidden = false;
    errorBanner.textContent = message;
  } else if (status !== "error") {
    errorBanner.hidden = true;
    errorBanner.textContent = "";
  }
  updateButtons();
}

function updateButtons() {
  const recording = callStatus === "listening";
  const working = callStatus === "processing" || callStatus === "generating";
  startCallButton.disabled = callStarted || recording || working || callStatus === "speaking";
  startSpeakingButton.disabled = recording || working;
  stopRecordingButton.disabled = !recording;
  resetButton.disabled = working;
  openingLanguage.disabled = callStarted || recording || working;
}

function showVoiceNote(text) {
  if (!text) {
    voiceNote.hidden = true;
    voiceNote.textContent = "";
    return;
  }
  voiceNote.hidden = false;
  voiceNote.textContent = text;
}

function availableVoices() {
  if (!window.speechSynthesis) return [];
  return window.speechSynthesis.getVoices();
}

function voiceGender(voice) {
  const raw = voice.gender ? String(voice.gender).toLowerCase() : "";
  if (raw.includes("female") || raw === "woman") return "female";
  if ((raw === "male" || raw === "man" || raw.includes("male")) && !raw.includes("female")) return "male";
  const label = `${voice.name || ""} ${voice.voiceURI || ""}`.toLowerCase();
  if (/\bfemale\b|\bwoman\b/.test(label)) return "female";
  if (/\bmale\b|\bman\b/.test(label)) return "male";
  return "unspecified";
}

function renderVoices() {
  const previous = voiceSelect.value || "auto";
  const gender = genderFilter.value;
  voiceSelect.replaceChildren();
  const automatic = document.createElement("option");
  automatic.value = "auto";
  automatic.textContent = "Automatic (match detected language)";
  voiceSelect.append(automatic);
  const voices = availableVoices().filter((voice) => gender === "all" || voiceGender(voice) === gender);
  voices.forEach((voice) => {
    const option = document.createElement("option");
    option.value = voice.voiceURI || voice.name;
    const genderLabel = voiceGender(voice);
    const suffix = genderLabel === "unspecified" ? "" : ` · ${genderLabel}`;
    option.textContent = `${voice.name} (${voice.lang || "unknown"})${suffix}`;
    voiceSelect.append(option);
  });
  const stillThere = Array.from(voiceSelect.options).some((option) => option.value === previous);
  voiceSelect.value = stillThere ? previous : "auto";
}

function chooseVoice(langCode) {
  const voices = availableVoices();
  const languageName = LANGUAGE_NAMES[langCode] || "this language";
  const selected = voiceSelect.value;
  if (selected && selected !== "auto") {
    const voice = voices.find((item) => item.voiceURI === selected || item.name === selected);
    if (!voice) {
      return { voice: null, note: "The selected voice is no longer available. The browser default will be used." };
    }
    const matches = (voice.lang || "").toLowerCase().replace(/_/g, "-").startsWith(langCode);
    return {
      voice,
      note: matches ? "" : `The selected voice does not match ${languageName}. Pronunciation may be unclear.`,
    };
  }

  let matches = voices.filter((voice) => (voice.lang || "").toLowerCase().replace(/_/g, "-").startsWith(langCode));
  const gender = genderFilter.value;
  if (gender !== "all") {
    const gendered = matches.filter((voice) => voiceGender(voice) === gender);
    if (gendered.length) {
      matches = gendered;
    } else if (matches.length) {
      return {
        voice: matches[0],
        note: `No ${languageName} voice clearly identifies as ${gender}. Playing another ${languageName} voice instead.`,
      };
    }
  }
  if (!matches.length) {
    return {
      voice: null,
      note: `No ${languageName} voice is installed in this browser. The reply will play in the default voice.`,
    };
  }
  return { voice: matches[0], note: "" };
}

function stamp() {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function addMessage(role, text, meta) {
  if (emptyState && emptyState.parentElement) emptyState.remove();
  const article = document.createElement("article");
  article.className = `bubble ${role}`;
  const metaLine = document.createElement("p");
  metaLine.className = "meta";
  metaLine.textContent = meta;
  const body = document.createElement("p");
  body.textContent = text;
  article.append(metaLine, body);
  messages.append(article);
  messages.scrollTop = messages.scrollHeight;
}

function clearMessages() {
  messages.replaceChildren();
  const empty = document.createElement("div");
  empty.className = "empty";
  empty.id = "emptyState";
  const title = document.createElement("h3");
  title.textContent = "No conversation yet";
  const copy = document.createElement("p");
  copy.textContent = "Start the call, then speak in Hindi, Marathi, or English. The language is detected from your voice, including when you switch mid-call.";
  empty.append(title, copy);
  messages.append(empty);
}

async function readError(response) {
  try {
    const data = await response.json();
    if (data && typeof data.detail === "string" && data.detail.trim()) return data.detail;
  } catch (_error) {
    return "The local server returned an unexpected error.";
  }
  return "The local server returned an unexpected error.";
}

function networkMessage(error) {
  if (error && error.name === "AbortError") {
    return "The AI took too long to respond. Please try again.";
  }
  if (error instanceof TypeError) {
    return "The local server is not available. Start it with python main.py and refresh this page.";
  }
  return error.message || "The request could not be completed.";
}

async function startCall() {
  if (callStarted || startCallButton.disabled) return;
  const token = epoch;
  cancelSpeech();
  setCallStatus("generating");
  const controller = new AbortController();
  activeController = controller;
  const killer = window.setTimeout(() => controller.abort(), 180000);
  try {
    const response = await fetch("/greet", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        conversation_id: conversationId,
        language: openingLanguage.value,
      }),
      signal: controller.signal,
    });
    if (token !== epoch) return;
    if (!response.ok) throw new Error(await readError(response));
    const data = await response.json();
    if (token !== epoch) return;
    callStarted = true;
    addMessage("ai", data.ai_response, `Assistant · ${data.language_name} · ${stamp()}`);
    await speak(data.ai_response, data.language, token);
  } catch (error) {
    if (token !== epoch) return;
    setCallStatus("error", networkMessage(error));
  } finally {
    window.clearTimeout(killer);
    if (activeController === controller) activeController = null;
  }
}

async function startSpeaking() {
  if (callStatus === "listening" || callStatus === "processing" || callStatus === "generating") return;
  cancelSpeech();
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setCallStatus("error", "This browser cannot use the microphone. Open http://127.0.0.1:8000 in Chrome.");
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
  } catch (error) {
    const name = error && error.name;
    if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
      setCallStatus("error", "Microphone permission was denied. Allow the microphone for this site in Chrome and try again.");
    } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      setCallStatus("error", "No microphone was found on this computer.");
    } else {
      setCallStatus("error", "The microphone could not be opened.");
    }
    return;
  }

  const audioContext = new AudioContext();
  await audioContext.resume();
  const source = audioContext.createMediaStreamSource(stream);
  const processor = audioContext.createScriptProcessor(4096, 1, 1);
  const mute = audioContext.createGain();
  mute.gain.value = 0;
  const chunks = [];
  processor.onaudioprocess = (event) => {
    chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
  };
  source.connect(processor);
  processor.connect(mute);
  mute.connect(audioContext.destination);
  recorder = { stream, audioContext, source, processor, mute, chunks, startedAt: Date.now() };
  setCallStatus("listening");
  elapsedTimer = window.setInterval(updateTimer, 200);
  autoStopTimer = window.setTimeout(() => stopAndSend(), 30000);
}

function updateTimer() {
  if (!recorder || callStatus !== "listening") return;
  const seconds = Math.min(30, Math.floor((Date.now() - recorder.startedAt) / 1000));
  const text = `Listening · 00:${String(seconds).padStart(2, "0")}`;
  statusText.textContent = text;
}

async function stopAndSend() {
  const current = recorder;
  if (!current) return;
  recorder = null;
  window.clearTimeout(autoStopTimer);
  window.clearInterval(elapsedTimer);
  const sampleRate = current.audioContext.sampleRate || 48000;
  current.processor.onaudioprocess = null;
  current.source.disconnect();
  current.processor.disconnect();
  current.mute.disconnect();
  current.stream.getTracks().forEach((track) => track.stop());
  await current.audioContext.close();

  const merged = mergeFloat32(current.chunks);
  if (!merged.length || merged.length / sampleRate < 0.4) {
    setCallStatus("error", "No speech was recorded. Speak a little longer and try again.");
    return;
  }
  const resampled = resample(merged, sampleRate, 16000);
  if (rms(resampled) < 0.004) {
    setCallStatus("error", "No speech was recorded. Check the microphone and try again.");
    return;
  }
  await sendAudio(encodeWav(resampled, 16000));
}

async function discardRecording() {
  const current = recorder;
  if (!current) return;
  recorder = null;
  window.clearTimeout(autoStopTimer);
  window.clearInterval(elapsedTimer);
  current.processor.onaudioprocess = null;
  current.source.disconnect();
  current.processor.disconnect();
  current.mute.disconnect();
  current.stream.getTracks().forEach((track) => track.stop());
  await current.audioContext.close();
}

async function sendAudio(blob) {
  const token = epoch;
  setCallStatus("processing");
  const form = new FormData();
  form.append("audio", blob, "recording.wav");
  form.append("conversation_id", conversationId);
  const controller = new AbortController();
  activeController = controller;
  const killer = window.setTimeout(() => controller.abort(), 180000);
  try {
    const response = await fetch("/chat?stream=1", {
      method: "POST",
      body: form,
      signal: controller.signal,
    });
    if (token !== epoch) return;
    if (!response.ok) throw new Error(await readError(response));
    if (!response.body) throw new Error("The local server returned an unexpected error.");
    await readStream(response, token);
  } catch (error) {
    if (token !== epoch) return;
    setCallStatus("error", networkMessage(error));
  } finally {
    window.clearTimeout(killer);
    if (activeController === controller) activeController = null;
  }
}

async function readStream(response, token) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let sawDone = false;
  while (true) {
    const { value, done } = await reader.read();
    if (token !== epoch) {
      await reader.cancel();
      return;
    }
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      if (!line.trim()) continue;
      let event;
      try {
        event = JSON.parse(line);
      } catch (_error) {
        throw new Error("The local server returned an unexpected error.");
      }
      if (event.stage === "transcript") {
        const confidence = typeof event.language_probability === "number"
          ? ` · ${Math.round(event.language_probability * 100)}%`
          : "";
        addMessage(
          "user",
          event.transcript,
          `You · ${event.language_name} · ${event.detected_language}${confidence} · ${stamp()}`,
        );
        setCallStatus("generating");
      } else if (event.stage === "done") {
        sawDone = true;
        callStarted = true;
        addMessage("ai", event.ai_response, `Assistant · ${event.language_name} · ${stamp()}`);
        await speak(event.ai_response, event.detected_language, token);
      } else if (event.stage === "error") {
        throw new Error(event.detail || "The recording could not be processed.");
      }
    }
  }
  if (!sawDone && token === epoch && callStatus !== "speaking" && callStatus !== "ready") {
    setCallStatus("error", "The server closed the response before the reply was ready.");
  }
}

function speak(text, langCode, token) {
  return new Promise((resolve) => {
    if (!window.speechSynthesis) {
      if (token === epoch) {
        setCallStatus("error", "This browser cannot play speech. Use Google Chrome.");
      }
      resolve();
      return;
    }
    const myToken = ++speakToken;
    const utterance = new SpeechSynthesisUtterance(text);
    const picked = chooseVoice(langCode);
    if (picked.voice) utterance.voice = picked.voice;
    utterance.lang = BCP47[langCode] || "en-US";
    utterance.rate = 1;
    utterance.pitch = 1;
    if (token === epoch) {
      setCallStatus("speaking");
      showVoiceNote(picked.note);
    }
    const finish = (failed) => {
      if (myToken !== speakToken || token !== epoch) {
        resolve();
        return;
      }
      if (failed) setCallStatus("error", "The browser could not play the selected voice.");
      else setCallStatus("ready");
      resolve();
    };
    utterance.onend = () => finish(false);
    utterance.onerror = (event) => {
      const reason = event.error || "";
      if (reason === "interrupted" || reason === "canceled" || reason === "cancelled") {
        finish(false);
        return;
      }
      finish(true);
    };
    window.speechSynthesis.cancel();
    window.setTimeout(() => {
      if (myToken !== speakToken || token !== epoch) {
        resolve();
        return;
      }
      window.speechSynthesis.speak(utterance);
    }, 60);
  });
}

function cancelSpeech() {
  speakToken += 1;
  if (window.speechSynthesis) window.speechSynthesis.cancel();
}

async function resetConversation() {
  epoch += 1;
  if (activeController) activeController.abort();
  cancelSpeech();
  await discardRecording();
  const previous = conversationId;
  conversationId = createId();
  callStarted = false;
  clearMessages();
  showVoiceNote("");
  setCallStatus("ready");
  renderMeta();
  try {
    const response = await fetch("/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: previous }),
    });
    if (!response.ok) throw new Error(await readError(response));
  } catch (_error) {
    setCallStatus("error", "The conversation was cleared on screen, but the server could not be reached to reset it. Restart the server if replies seem to remember the old call.");
  }
}

function mergeFloat32(chunks) {
  const length = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const merged = new Float32Array(length);
  let offset = 0;
  chunks.forEach((chunk) => {
    merged.set(chunk, offset);
    offset += chunk.length;
  });
  return merged;
}

function resample(input, fromRate, toRate) {
  if (fromRate === toRate) return input;
  const ratio = fromRate / toRate;
  const length = Math.max(1, Math.round(input.length / ratio));
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    const position = index * ratio;
    const left = Math.floor(position);
    const fraction = position - left;
    const sampleA = input[left] || 0;
    const sampleB = input[Math.min(left + 1, input.length - 1)] || sampleA;
    output[index] = sampleA + (sampleB - sampleA) * fraction;
  }
  return output;
}

function rms(samples) {
  if (!samples.length) return 0;
  let sum = 0;
  let count = 0;
  for (let index = 0; index < samples.length; index += 20) {
    sum += samples[index] * samples[index];
    count += 1;
  }
  return Math.sqrt(sum / count);
}

function encodeWav(samples, sampleRate) {
  const dataSize = samples.length * 2;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);
  const write = (offset, text) => {
    for (let index = 0; index < text.length; index += 1) {
      view.setUint8(offset + index, text.charCodeAt(index));
    }
  };
  write(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  write(8, "WAVE");
  write(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  write(36, "data");
  view.setUint32(40, dataSize, true);
  let offset = 44;
  for (let index = 0; index < samples.length; index += 1) {
    const sample = Math.max(-1, Math.min(1, samples[index]));
    view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
    offset += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}
