var cam = { ok: false }, mic = { ok: false }, face = { ok: false };
var video = document.getElementById("preview");
var testBtn = document.getElementById("test-btn");
var verifyBtn = document.getElementById("verify-btn");
var consent = document.getElementById("consent");
var continueBtn = document.getElementById("continue-btn");

function setPill(id, ok, text) {
    var el = document.getElementById(id);
    el.textContent = text;
    el.className = "pill " + (ok ? "ok" : "bad");
}

function updateContinue() {
    continueBtn.disabled = !(cam.ok && mic.ok && face.ok && consent.checked);
}

var fsOk = !!document.documentElement.requestFullscreen;
setPill("fs-status", fsOk, fsOk ? "Supported" : "Not supported");

testBtn.addEventListener("click", async function () {
    try {
        var stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });

        video.srcObject = stream;
        document.getElementById("cam-placeholder").classList.add("hidden");
        cam.ok = stream.getVideoTracks().length > 0;
        mic.ok = stream.getAudioTracks().length > 0;
        setPill("cam-status", cam.ok, cam.ok ? "Working" : "Not found");
        setPill("mic-status", mic.ok, mic.ok ? "Working" : "Not found");
        verifyBtn.disabled = !cam.ok;

        var ctx = new (window.AudioContext || window.webkitAudioContext)();
        var analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        ctx.createMediaStreamSource(stream).connect(analyser);
        var data = new Uint8Array(analyser.frequencyBinCount);
        var bar = document.getElementById("mic-level");

        (function draw() {
            analyser.getByteFrequencyData(data);
            var avg = data.reduce(function (a, b) { return a + b; }, 0) / data.length;
            bar.style.width = Math.min(100, avg * 2.2) + "%";
            requestAnimationFrame(draw);
        })();

        testBtn.textContent = "Test again";
    } catch (err) {
        setPill("cam-status", false, "Blocked");
        setPill("mic-status", false, "Blocked");
        document.getElementById("cam-placeholder").textContent =
            "Access was denied. Allow camera and microphone in your browser's address bar, then try again.";
    }
    updateContinue();
});

verifyBtn.addEventListener("click", async function () {
    var msg = document.getElementById("face-msg");
    var banner = document.getElementById("challenge");

    function showMsg(text, ok) {
        msg.textContent = text;
        msg.className = "match-msg " + (ok ? "ok" : "bad");
    }

    verifyBtn.disabled = true;
    face.ok = false;
    updateContinue();
    document.getElementById("face-status").className = "pill wait";
    document.getElementById("face-status").textContent = "In progress";
    showMsg("", true);

    try {
        var start = await postJSON("/api/liveness/start", {});
        if (!start.ok) throw new Error("start failed");

        banner.classList.remove("hidden");
        var outcome = await runLiveness(video, start.steps, {
            steps: start.steps,
            prompt: function (text) { banner.textContent = text; }
        });
        banner.classList.add("hidden");

        if (!outcome.ok) {
            setPill("face-status", false, "Not verified");
            showMsg(outcome.message, false);
            verifyBtn.disabled = false;
            return;
        }

        showMsg("Checking your identity...", true);
        var result = await postJSON("/api/liveness/complete", {
            nonce: start.nonce, steps: start.steps, image: outcome.image
        });

        face.ok = result.ok;
        setPill("face-status", result.ok, result.ok ? "Verified" : "Not verified");
        showMsg(result.message, result.ok);
        verifyBtn.disabled = result.ok;
    } catch (e) {
        banner.classList.add("hidden");
        setPill("face-status", false, "Not verified");
        showMsg("Something went wrong. Please try again.", false);
        verifyBtn.disabled = false;
    }
    updateContinue();
});

consent.addEventListener("change", updateContinue);