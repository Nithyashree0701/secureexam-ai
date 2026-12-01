// Object monitoring. Load this AFTER monitor.js (it uses report() and MESSAGES).
var OBJ = { intervalMs: 2000, window: 3, needed: 2, cooldownMs: 15000 };
var OBJECT_TYPES = ["PHONE_DETECTED", "BOOK_DETECTED", "SECOND_SCREEN", "EXTRA_PERSON"];

Object.assign(MESSAGES, {
    PHONE_DETECTED: "A mobile phone was detected. Phones are not allowed during the exam.",
    BOOK_DETECTED: "A book or notes were detected. Please remove them from view.",
    SECOND_SCREEN: "A second screen or laptop was detected. Please remove it.",
    EXTRA_PERSON: "Another person was detected. Only the candidate may be present."
});

var objRunning = false, objBusy = false, objVideo = null;
var objHistory = {}, objLastSent = {};

function handleDetections(list) {
    var seen = {};
    list.forEach(function (d) { seen[d.type] = true; });
    var now = Date.now();

    OBJECT_TYPES.forEach(function (type) {
        var h = objHistory[type] || (objHistory[type] = []);
        h.push(!!seen[type]);
        if (h.length > OBJ.window) h.shift();

        var hits = h.filter(Boolean).length;
        var cooled = !objLastSent[type] || now - objLastSent[type] >= OBJ.cooldownMs;
        if (hits >= OBJ.needed && cooled) {
            objLastSent[type] = now;
            h.length = 0;
            report(type);
        }
    });
}

async function objectTick() {
    if (!objRunning) return;
    if (!objBusy && objVideo.readyState >= 2 && objVideo.videoWidth > 0) {
        objBusy = true;
        try {
            var result = await postJSON("/api/detect", { image: captureFrame(objVideo) });
            if (result.ok) handleDetections(result.detections);
        } catch (e) { /* skip this frame */ }
        objBusy = false;
    }
    setTimeout(objectTick, OBJ.intervalMs);
}

function startObjectMonitoring(video) {
    objVideo = video;
    objRunning = true;
    objectTick();
}

function stopObjectMonitoring() {
    objRunning = false;
}