// Deepfake monitoring (experimental). Load AFTER monitor.js.
var DF = { intervalMs: 8000, window: 4, needed: 3, cooldownMs: 60000 };

MESSAGES.DEEPFAKE_SUSPECTED = "Your video feed was flagged for administrator review.";

var dfRunning = false, dfBusy = false, dfVideo = null, dfHistory = [], dfLastSent = 0;

async function deepfakeTick() {
    if (!dfRunning) return;
    if (!dfBusy && dfVideo.readyState >= 2 && dfVideo.videoWidth > 0) {
        dfBusy = true;
        try {
            var result = await postJSON("/api/deepfake", { image: captureFrame(dfVideo) });
            if (result.ok && result.checked) {
                dfHistory.push(!!result.suspicious);
                if (dfHistory.length > DF.window) dfHistory.shift();

                var hits = dfHistory.filter(Boolean).length;
                var now = Date.now();
                if (hits >= DF.needed && now - dfLastSent >= DF.cooldownMs) {
                    dfLastSent = now;
                    dfHistory.length = 0;
                    report("DEEPFAKE_SUSPECTED");
                }
            }
        } catch (e) { /* skip this check */ }
        dfBusy = false;
    }
    setTimeout(deepfakeTick, DF.intervalMs);
}

function startDeepfakeMonitoring(video) {
    dfVideo = video;
    dfRunning = true;
    deepfakeTick();
}

function stopDeepfakeMonitoring() {
    dfRunning = false;
}