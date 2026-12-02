// ---- Settings you can tune ----
var MONITOR = {
    intervalMs: 100,          // how often a frame is analysed
    calibrationFrames: 30,    // frames used to learn the candidate's normal position
    yawLimit: 0.12,           // head turn left/right
    pitchLimit: 0.12,         // head tilt down
    gazeLimit: 0.15,          // eyes sideways
    cooldownMs: 10000,        // minimum time between two reports of the same type
    holdMs: {                 // how long a behaviour must continue before it counts
        NO_FACE: 3000,
        MULTIPLE_FACES: 2000,
        LOOKING_AWAY: 2500,
        LOOKING_DOWN: 2500,
        GAZE_OFF_SCREEN: 3000
    }
};

var MESSAGES = {
    NO_FACE: "Your face is not visible. Please stay in front of the camera.",
    MULTIPLE_FACES: "More than one person is visible. Only the candidate may be in view.",
    LOOKING_AWAY: "Please keep your head facing the screen.",
    LOOKING_DOWN: "Please do not look down. Keep your eyes on the screen.",
    GAZE_OFF_SCREEN: "Please keep your eyes on the screen."
};

var mesh = null, running = false, videoEl = null;
var baseline = null, samples = [];
var since = {}, lastSent = {}, violationCount = 0, bannerTimer = null;

function setStatus(text, cls) {
    var el = document.getElementById("monitor-status");
    if (el) { el.textContent = text; el.className = "pill " + cls; }
}



function measure(lm) {
    var yaw = (lm[1].x - lm[234].x) / (lm[454].x - lm[234].x);
    var pitch = (lm[1].y - lm[10].y) / (lm[152].y - lm[10].y);
    var left = (lm[468].x - lm[33].x) / (lm[133].x - lm[33].x);
    var right = (lm[473].x - lm[362].x) / (lm[263].x - lm[362].x);
    return { yaw: yaw, pitch: pitch, gaze: (left + right) / 2 };
}

function average(list, key) {
    return list.reduce(function (sum, m) { return sum + m[key]; }, 0) / list.length;
}

var stageNow = 0;
var STAGE_TEXT = {
    1: "Warning: repeated integrity violations have been recorded. Please follow the exam rules.",
    2: "FINAL WARNING: if violations continue, your exam will be ended automatically."
};

function setStage(stage) {
    var el = document.getElementById("stage-badge");
    if (!el) return;
    el.textContent = ["Normal", "Warning", "Final warning", "Ending exam"][stage] || "Normal";
    el.className = "pill " + (stage === 0 ? "ok" : stage === 1 ? "warn" : "bad");
}

function showWarning(text, ms) {
    var el = document.getElementById("warning-banner");
    if (!el) return;
    el.textContent = text;
    el.classList.remove("hidden");
    clearTimeout(bannerTimer);
    bannerTimer = setTimeout(function () { el.classList.add("hidden"); }, ms || 5000);
}

async function report(type) {
    showWarning(MESSAGES[type]);
    var sound = "notice";
    try {
        var result = await postJSON("/api/violation", { type: type, image: captureFrame(videoEl) });
        if (result.ok) {
            violationCount = result.total;
            var counter = document.getElementById("violation-count");
            if (counter) counter.textContent = violationCount;

            var stage = result.stage || 0;
            setStage(stage);

            if (result.suspend) {
                sound = "suspend";
                showWarning("Your exam is being ended because of repeated integrity violations.", 9000);
                if (typeof suspendExam === "function") setTimeout(suspendExam, 3000);
            } else if (stage > stageNow && stage >= 1) {
                sound = stage >= 2 ? "final" : "warning";
                showWarning(STAGE_TEXT[stage], 8000);
            }
            if (stage > stageNow) stageNow = stage;
        }
    } catch (e) { /* keep monitoring even if one report fails */ }
    if (typeof playAlarm === "function") playAlarm(sound);
}

function evaluate(conditions) {
    var now = Date.now();
    Object.keys(MONITOR.holdMs).forEach(function (type) {
        if (conditions[type]) {
            if (!since[type]) since[type] = now;
            var held = now - since[type] >= MONITOR.holdMs[type];
            var cooled = !lastSent[type] || now - lastSent[type] >= MONITOR.cooldownMs;
            if (held && cooled) {
                lastSent[type] = now;
                report(type);
            }
        } else {
            since[type] = null;
        }
    });
}

function onResults(results) {
    var faces = results.multiFaceLandmarks || [];

    // Phase 1: learn the candidate's normal position
    if (!baseline) {
        setStatus("Calibrating... look at the screen", "wait");
        if (faces.length === 1) samples.push(measure(faces[0]));
        if (samples.length >= MONITOR.calibrationFrames) {
            baseline = {
                yaw: average(samples, "yaw"),
                pitch: average(samples, "pitch"),
                gaze: average(samples, "gaze")
            };
            setStatus("Monitoring active", "ok");
        }
        return;
    }

    // Phase 2: compare against the baseline
    var c = {
        NO_FACE: faces.length === 0,
        MULTIPLE_FACES: faces.length > 1,
        LOOKING_AWAY: false,
        LOOKING_DOWN: false,
        GAZE_OFF_SCREEN: false
    };

    if (faces.length === 1) {
        var m = measure(faces[0]);
        c.LOOKING_AWAY = Math.abs(m.yaw - baseline.yaw) > MONITOR.yawLimit;
        c.LOOKING_DOWN = (m.pitch - baseline.pitch) > MONITOR.pitchLimit;
        // eye direction only matters when the head itself is facing the screen
        c.GAZE_OFF_SCREEN = !c.LOOKING_AWAY && Math.abs(m.gaze - baseline.gaze) > MONITOR.gazeLimit;
    }

    evaluate(c);
    var anyActive = Object.keys(c).some(function (k) { return c[k]; });
    setStatus(anyActive ? "Attention needed" : "Monitoring active", anyActive ? "bad" : "ok");
}

async function loop() {
    if (!running) return;
    if (videoEl.readyState >= 2 && videoEl.videoWidth > 0) {
        try { await mesh.send({ image: videoEl }); } catch (e) { /* skip a bad frame */ }
    }
    setTimeout(loop, MONITOR.intervalMs);
}

function startMonitoring(video) {
    videoEl = video;
    mesh = new FaceMesh({
        locateFile: function (file) {
            return "https://cdn.jsdelivr.net/npm/@mediapipe/face_mesh@0.4.1633559619/" + file;
        }
    });
    mesh.setOptions({
        maxNumFaces: 2,
        refineLandmarks: true,
        minDetectionConfidence: 0.5,
        minTrackingConfidence: 0.5
    });
    mesh.onResults(onResults);
    running = true;
    setStatus("Loading monitor...", "wait");
    loop();
}

function stopMonitoring() {
    running = false;
}