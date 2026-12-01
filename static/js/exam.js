var DURATION_SECONDS = 30 * 60;
var overlay = document.getElementById("begin-overlay");
var timerEl = document.getElementById("timer");
var examForm = document.getElementById("exam-form");
var stream = null;

function format(s) {
    var m = Math.floor(s / 60), r = s % 60;
    return (m < 10 ? "0" : "") + m + ":" + (r < 10 ? "0" : "") + r;
}

function startTimer() {
    var left = DURATION_SECONDS;
    timerEl.textContent = format(left);
    var t = setInterval(function () {
        left--;
        timerEl.textContent = format(left);
        if (left <= 300) timerEl.classList.add("low");
        if (left <= 0) {
            clearInterval(t);
            stopCamera();
            examForm.submit();
        }
    }, 1000);
}

function stopCamera() {
    stopDeepfakeMonitoring();
    stopAudioMonitoring();
    stopObjectMonitoring();
    stopBrowserMonitoring();
    stopMonitoring();
    if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
}

function suspendExam() {
    if (examForm.dataset.ending) return;
    examForm.dataset.ending = "1";
    stopCamera();
    if (document.fullscreenElement) document.exitFullscreen().catch(function () {});
    examForm.submit();
}

document.getElementById("begin-btn").addEventListener("click", async function () {
    try {
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
        document.getElementById("cam").srcObject = stream;
    } catch (e) {
        alert("Camera and microphone access is required to take this exam.");
        return;
    }

    try {
        await document.documentElement.requestFullscreen();
    } catch (e) { /* full screen is optional for now */ }

    overlay.classList.add("hidden");
    startTimer();
    startMonitoring(document.getElementById("cam"));
    startBrowserMonitoring();
    startObjectMonitoring(document.getElementById("cam"));
    startAudioMonitoring(stream);
    startDeepfakeMonitoring(document.getElementById("cam"));
});

examForm.addEventListener("submit", stopCamera);