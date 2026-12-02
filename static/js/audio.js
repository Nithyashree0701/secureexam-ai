// Audio monitoring. Load AFTER monitor.js (it uses report() and MESSAGES).
var AUD = {
    intervalMs: 100,
    calibFrames: 30,        // 3 s to learn the room's normal noise
    loudAboveDb: 18,        // loud = this far above the baseline
    loudFloorDb: -35,       // and never quieter than this
    loudHoldMs: 1500,
    speechAboveDb: 8,
    speechFloorDb: -50,
    voiceRatio: 0.55,       // share of energy in the 300-3400 Hz voice band
    speechWindow: 50,       // last 5 s
    speechShare: 0.5,
    cooldownMs: 20000,
    clipSeconds: 5
};

Object.assign(MESSAGES, {
    LOUD_NOISE: "Loud noise was detected. Please keep your environment quiet.",
    SPEECH_DETECTED: "Speech was detected. Talking is not allowed during the exam.",
    MULTIPLE_VOICES: "More than one voice may be present. Only the candidate may be in the room."
});

var aud = {
    ctx: null, analyser: null, proc: null, mute: null, timer: null,
    chunks: [], samples: 0, calib: [], baseline: null,
    speechFlags: [], loudSince: null, lastSent: {}, lastAnalysis: 0,
    running: false, busy: false, td: null, fd: null
};

function setAudioStatus(text, cls) {
    var el = document.getElementById("audio-status");
    if (el) { el.textContent = text; el.className = "pill " + cls; }
}

    function audioFire(type) {
    if (typeof alarmActive === "function" && alarmActive()) return false;   // ignore our own alarm
    var now = Date.now();
    if (aud.lastSent[type] && now - aud.lastSent[type] < AUD.cooldownMs) return false;
    aud.lastSent[type] = now;
    report(type);
    return true;
}

function writeText(view, offset, text) {
    for (var i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i));
}

function buildWavBlob() {
    var all = new Float32Array(aud.samples), offset = 0;
    aud.chunks.forEach(function (c) { all.set(c, offset); offset += c.length; });

    var ratio = aud.ctx.sampleRate / 16000;
    var n = Math.floor(all.length / ratio);
    var pcm = new Int16Array(n);
    for (var i = 0; i < n; i++) {
        var s = Math.floor(i * ratio), e = Math.max(s + 1, Math.floor((i + 1) * ratio)), sum = 0;
        for (var j = s; j < e && j < all.length; j++) sum += all[j];
        var v = Math.max(-1, Math.min(1, sum / (e - s)));
        pcm[i] = v < 0 ? v * 32768 : v * 32767;
    }

    var header = new DataView(new ArrayBuffer(44));
    writeText(header, 0, "RIFF");  header.setUint32(4, 36 + pcm.length * 2, true);
    writeText(header, 8, "WAVE");  writeText(header, 12, "fmt ");
    header.setUint32(16, 16, true); header.setUint16(20, 1, true); header.setUint16(22, 1, true);
    header.setUint32(24, 16000, true); header.setUint32(28, 32000, true);
    header.setUint16(32, 2, true); header.setUint16(34, 16, true);
    writeText(header, 36, "data"); header.setUint32(40, pcm.length * 2, true);
    return new Blob([header, pcm.buffer], { type: "audio/wav" });
}

async function analyseClip() {
    var now = Date.now();
    if (aud.busy || now - aud.lastAnalysis < AUD.cooldownMs) return;
    aud.busy = true;
    aud.lastAnalysis = now;
    try {
        var response = await fetch("/api/audio/analyze", { method: "POST", body: buildWavBlob() });
        var result = await response.json();
        if (result.ok && result.multiple) audioFire("MULTIPLE_VOICES");
    } catch (e) { /* skip this clip */ }
    aud.busy = false;
}

function audioTick() {
    if (!aud.running) return;

    aud.analyser.getFloatTimeDomainData(aud.td);
    var sumSq = 0;
    for (var i = 0; i < aud.td.length; i++) sumSq += aud.td[i] * aud.td[i];
    var db = 20 * Math.log10(Math.sqrt(sumSq / aud.td.length) + 1e-8);

    // Calibration: learn how noisy the room normally is
    if (aud.baseline === null) {
        aud.calib.push(db);
        if (aud.calib.length >= AUD.calibFrames) {
            aud.baseline = aud.calib.reduce(function (a, b) { return a + b; }, 0) / aud.calib.length;
            setAudioStatus("Listening", "ok");
        } else {
            setAudioStatus("Calibrating... stay quiet", "wait");
        }
        aud.timer = setTimeout(audioTick, AUD.intervalMs);
        return;
    }

    // Share of energy in the human voice band (300-3400 Hz)
    aud.analyser.getFloatFrequencyData(aud.fd);
    var binHz = aud.ctx.sampleRate / aud.analyser.fftSize, voice = 0, total = 0;
    for (var k = 1; k < aud.fd.length; k++) {
        var p = isFinite(aud.fd[k]) ? Math.pow(10, aud.fd[k] / 10) : 0;
        total += p;
        var hz = k * binHz;
        if (hz >= 300 && hz <= 3400) voice += p;
    }
    var ratio = total > 0 ? voice / total : 0;

    // Loud noise must last 1.5 s
    var now = Date.now();
    if (db > Math.max(aud.baseline + AUD.loudAboveDb, AUD.loudFloorDb)) {
        if (!aud.loudSince) aud.loudSince = now;
        if (now - aud.loudSince >= AUD.loudHoldMs) audioFire("LOUD_NOISE");
    } else {
        aud.loudSince = null;
    }

    // Speech must be present in at least half of the last 5 s
    var isSpeech = db > Math.max(aud.baseline + AUD.speechAboveDb, AUD.speechFloorDb) && ratio > AUD.voiceRatio;
    aud.speechFlags.push(isSpeech);
    if (aud.speechFlags.length > AUD.speechWindow) aud.speechFlags.shift();

    if (aud.speechFlags.length === AUD.speechWindow) {
        var share = aud.speechFlags.filter(Boolean).length / AUD.speechWindow;
        if (share >= AUD.speechShare) {
            audioFire("SPEECH_DETECTED");
            analyseClip();
        }
    }

    aud.timer = setTimeout(audioTick, AUD.intervalMs);
}

function startAudioMonitoring(stream) {
    if (!stream.getAudioTracks().length) { setAudioStatus("No microphone", "bad"); return; }

    aud.ctx = new (window.AudioContext || window.webkitAudioContext)();
    if (aud.ctx.state === "suspended") aud.ctx.resume();

    var source = aud.ctx.createMediaStreamSource(stream);
    aud.analyser = aud.ctx.createAnalyser();
    aud.analyser.fftSize = 2048;
    aud.td = new Float32Array(aud.analyser.fftSize);
    aud.fd = new Float32Array(aud.analyser.frequencyBinCount);
    source.connect(aud.analyser);

    // Keep the last few seconds of raw audio for the server-side check
    var maxSamples = AUD.clipSeconds * aud.ctx.sampleRate;
    aud.proc = aud.ctx.createScriptProcessor(4096, 1, 1);
    aud.proc.onaudioprocess = function (e) {
        var data = e.inputBuffer.getChannelData(0);
        aud.chunks.push(new Float32Array(data));
        aud.samples += data.length;
        while (aud.samples - aud.chunks[0].length >= maxSamples) {
            aud.samples -= aud.chunks.shift().length;
        }
    };
    // Connect through a muted gain node so the microphone is never played back
    aud.mute = aud.ctx.createGain();
    aud.mute.gain.value = 0;
    source.connect(aud.proc);
    aud.proc.connect(aud.mute);
    aud.mute.connect(aud.ctx.destination);

    aud.running = true;
    setAudioStatus("Starting...", "wait");
    audioTick();
}

function stopAudioMonitoring() {
    aud.running = false;
    clearTimeout(aud.timer);
    try { if (aud.proc) aud.proc.disconnect(); } catch (e) {}
    try { if (aud.ctx) aud.ctx.close(); } catch (e) {}
}