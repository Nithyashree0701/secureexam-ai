var LV = {
    intervalMs: 80,
    calibFrames: 12,       // frames used to learn your normal eyes and head position
    blinkRatio: 0.7,       // eyes count as closed below 70% of the open value
    turnDelta: 0.15,       // how far the head must turn
    centerTolerance: 0.06, // "back at centre" tolerance
    holdFrames: 5,
    stepTimeoutMs: 10000
};

var LV_TEXT = {
    BLINK: "Blink your eyes slowly",
    TURN_LEFT: "Turn your head to your left",
    TURN_RIGHT: "Turn your head to your right",
    CENTER: "Look straight at the camera and hold still"
};

var lvMesh = null, lvCtx = null, lvAspect = 1.33;

function lvGetMesh() {
    if (!lvMesh) {
        lvMesh = new FaceMesh({
            locateFile: function (file) {
                return "https://cdn.jsdelivr.net/npm/@mediapipe/face_mesh@0.4.1633559619/" + file;
            }
        });
        lvMesh.setOptions({ maxNumFaces: 2, refineLandmarks: false, minDetectionConfidence: 0.5, minTrackingConfidence: 0.5 });
        lvMesh.onResults(function (r) { if (lvCtx) lvCtx.handle(r); });
    }
    return lvMesh;
}

function lvDist(a, b) {
    return Math.hypot((a.x - b.x) * lvAspect, a.y - b.y);
}

function lvEyeRatio(lm, outer, inner, t1, b1, t2, b2) {
    return (lvDist(lm[t1], lm[b1]) + lvDist(lm[t2], lm[b2])) / (2 * lvDist(lm[outer], lm[inner]));
}

function lvMeasure(lm) {
    var yaw = (lm[1].x - lm[234].x) / (lm[454].x - lm[234].x);
    var left = lvEyeRatio(lm, 33, 133, 159, 145, 158, 153);
    var right = lvEyeRatio(lm, 362, 263, 386, 374, 385, 380);
    return { yaw: yaw, ear: (left + right) / 2 };
}

function lvPercentile(list, p) {
    var s = list.slice().sort(function (a, b) { return a - b; });
    return s[Math.min(s.length - 1, Math.floor(p * s.length))];
}

// Resolves with { ok, image } or { ok: false, message }
function runLiveness(video, steps, ui) {
    return new Promise(function (resolve) {
        var running = true;
        var s = {
            phase: "calibrate", samples: [], idx: 0,
            baseYaw: 0, openEar: 0, closedSeen: false,
            stepStart: 0, centered: 0
        };

        function finish(result) {
            running = false;
            lvCtx = null;
            resolve(result);
        }

        function prompt(text) { ui.prompt(text); }

        s.handle = function (results) {
            var faces = results.multiFaceLandmarks || [];
            if (faces.length !== 1) {
                s.centered = 0;
                prompt(faces.length === 0 ? "Face not visible. Look at the camera." : "Only one person may be in view.");
                return;
            }
            var m = lvMeasure(faces[0]);
            var now = Date.now();

            if (s.phase === "calibrate") {
                prompt("Look straight at the camera and keep your eyes open");
                s.samples.push(m);
                if (s.samples.length >= LV.calibFrames) {
                    s.baseYaw = s.samples.reduce(function (a, b) { return a + b.yaw; }, 0) / s.samples.length;
                    s.openEar = lvPercentile(s.samples.map(function (x) { return x.ear; }), 0.75);
                    s.phase = "steps";
                    s.stepStart = now;
                }
                return;
            }

            if (s.phase === "steps") {
                var step = ui.steps[s.idx];
                prompt("Step " + (s.idx + 1) + " of " + ui.steps.length + ": " + LV_TEXT[step]);

                if (now - s.stepStart > LV.stepTimeoutMs) {
                    finish({ ok: false, message: "The challenge timed out. Please try again." });
                    return;
                }

                var passed = false;
                if (step === "BLINK") {
                    if (m.ear < s.openEar * LV.blinkRatio) s.closedSeen = true;
                    else if (s.closedSeen && m.ear > s.openEar * 0.85) passed = true;
                } else if (step === "TURN_LEFT") {
                    passed = (m.yaw - s.baseYaw) > LV.turnDelta;
                } else if (step === "TURN_RIGHT") {
                    passed = (s.baseYaw - m.yaw) > LV.turnDelta;
                }

                if (passed) {
                    s.idx++;
                    s.phase = "recenter";
                    s.centered = 0;
                }
                return;
            }

            if (s.phase === "recenter") {
                prompt(s.idx >= ui.steps.length ? LV_TEXT.CENTER : "Good. Return to the centre");
                if (Math.abs(m.yaw - s.baseYaw) < LV.centerTolerance) s.centered++;
                else s.centered = 0;

                if (s.centered >= LV.holdFrames) {
                    if (s.idx >= ui.steps.length) {
                        finish({ ok: true, image: captureFrame(video) });
                    } else {
                        s.phase = "steps";
                        s.stepStart = Date.now();
                        s.closedSeen = false;
                    }
                }
            }
        };

        lvCtx = s;

        (async function loop() {
            if (!running) return;
            if (video.readyState >= 2 && video.videoWidth > 0) {
                lvAspect = video.videoWidth / video.videoHeight;
                try { await lvGetMesh().send({ image: video }); } catch (e) { /* skip frame */ }
            }
            setTimeout(loop, LV.intervalMs);
        })();
    });
}