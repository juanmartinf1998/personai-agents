"use strict";
/* Voice: microphone dictation (Web Speech API) and reading answers aloud. Free: the browser does it. */

const voice = (() => {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const canListen = !!Recognition;
  const canSpeak = "speechSynthesis" in window;
  let active = null;

  function attach(textarea) {
    if (!canListen || textarea.dataset.voiceReady) return;
    textarea.dataset.voiceReady = "1";
    let wrap = textarea.parentElement;
    if (!wrap.classList.contains("voice-wrap")) {
      wrap = document.createElement("div");
      wrap.className = "voice-wrap";
      textarea.replaceWith(wrap);
      wrap.appendChild(textarea);
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "mic-btn";
    btn.title = "Dictate";
    btn.setAttribute("aria-label", "Dictate with the microphone");
    btn.textContent = "🎙️";
    wrap.appendChild(btn);
    btn.addEventListener("click", () => (active ? stop() : start(textarea, btn)));
  }

  function start(textarea, btn) {
    const rec = new Recognition();
    rec.lang = navigator.language || "en-US";
    rec.interimResults = true;
    rec.continuous = false;
    const base = textarea.value ? `${textarea.value.trim()} ` : "";
    rec.onresult = (e) => {
      let text = "";
      for (const r of e.results) text += r[0].transcript;
      textarea.value = base + text;
    };
    rec.onerror = (e) => { if (e.error === "not-allowed") toast("Allow the microphone in your browser to dictate."); };
    rec.onend = () => { btn.classList.remove("listening"); active = null; textarea.focus(); };
    active = rec;
    btn.classList.add("listening");
    rec.start();
  }

  function stop() { active?.stop(); }

  function speak(markdown) {
    if (!canSpeak || !markdown) return;
    speechSynthesis.cancel();
    const plain = markdown
      .replace(/```[\s\S]*?```/g, " ")
      .replace(/\[(\d+)\]/g, "")
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      .replace(/https?:\/\/\S+/g, "")
      .replace(/[#*_>`|-]+/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 3000);
    const u = new SpeechSynthesisUtterance(plain);
    // Rough language guess so Spanish answers aren't read with an English voice
    const spanish = /[ñ¿¡]|\b(que|para|los|las|una|con|del)\b/i.test(plain);
    u.lang = spanish ? "es-ES" : "en-US";
    const voiceMatch = speechSynthesis.getVoices().find((v) => v.lang.startsWith(spanish ? "es" : "en"));
    if (voiceMatch) u.voice = voiceMatch;
    speechSynthesis.speak(u);
  }

  function stopSpeaking() { if (canSpeak) speechSynthesis.cancel(); }

  document.querySelectorAll("textarea[data-voice]").forEach(attach);
  document.addEventListener("app:answer", (e) => { if (store.get("voice_auto", false)) speak(e.detail); });
  return { attach, speak, stopSpeaking, canListen, canSpeak };
})();
