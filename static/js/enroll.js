var video = document.getElementById("enroll-video");
var startBtn = document.getElementById("enroll-start");
var captureBtn = document.getElementById("enroll-capture");
var msg = document.getElementById("enroll-msg");
var stream = null;

function show(text, ok) {
    msg.textContent = text;
    msg.className = "match-msg " + (ok ? "ok" : "bad");
}

startBtn.addEventListener("click", async function () {
    try {
        stream = await navigator.mediaDevices.getUserMedia({ video: true });
        video.srcObject = stream;
        document.getElementById("enroll-placeholder").classList.add("hidden");
        captureBtn.disabled = false;
        startBtn.textContent = "Camera on";
        startBtn.disabled = true;
    } catch (e) {
        show("Camera access was denied. Allow it in the address bar and try again.", false);
    }
});

captureBtn.addEventListener("click", async function () {
    captureBtn.disabled = true;
    show("Checking your face...", true);
    var result = await postJSON("/api/face/enroll", { image: captureFrame(video) });
    show(result.message, result.ok);
    if (result.ok) {
        stream.getTracks().forEach(function (t) { t.stop(); });
        setTimeout(function () { window.location.href = "/exam"; }, 1200);
    } else {
        captureBtn.disabled = false;
    }
});