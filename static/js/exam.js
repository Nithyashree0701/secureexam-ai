var DATA = JSON.parse(document.getElementById("exam-data").textContent);
var questions = DATA.questions;
var state = questions.map(function (q) {
    var saved = DATA.answers[String(q.id)];
    return { visited: !!saved, selected: saved ? saved.selected : null, marked: saved ? saved.marked : false };
});

var current = 0;
var stream = null;
var pending = [];
var endAt = Date.now() + DATA.remaining * 1000;   // the deadline comes from the server
var examForm = document.getElementById("exam-form");
var timerEl = document.getElementById("timer");
var paletteEl = document.getElementById("palette");
var buttons = [];
var STATES = ["nv", "na", "an", "mk", "am"];

function pad(n) { return (n < 10 ? "0" : "") + n; }
function num(n) { return String(Math.round(n * 100) / 100); }

function stateOf(s) {
    if (s.marked) return s.selected ? "am" : "mk";
    if (s.selected) return "an";
    return s.visited ? "na" : "nv";
}

// ---------- Saving ----------
function persist(i) {
    var s = state[i];
    var p = fetch("/api/exam/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        keepalive: true,
        body: JSON.stringify({ question_id: questions[i].id, selected: s.selected, marked: s.marked })
    }).then(function (r) { return r.json(); })
      .then(function (res) { if (!res.ok) showWarning(res.message || "Your answer could not be saved."); })
      .catch(function () { showWarning("Your answer could not be saved. Please check your connection."); });
    pending.push(p);
}

// ---------- Rendering ----------
function buildPalette() {
    questions.forEach(function (q, i) {
        var b = document.createElement("button");
        b.type = "button";
        b.textContent = i + 1;
        b.setAttribute("aria-label", "Go to question " + (i + 1));
        b.addEventListener("click", function () { goTo(i); });
        paletteEl.appendChild(b);
        buttons.push(b);
    });
}

function renderPalette() {
    var counts = { nv: 0, na: 0, an: 0, mk: 0, am: 0 };
    state.forEach(function (s, i) {
        var c = stateOf(s);
        counts[c]++;
        buttons[i].className = "q-btn st-" + c + (i === current ? " current" : "");
    });
    STATES.forEach(function (k) { document.getElementById("n-" + k).textContent = counts[k]; });
}

function renderQuestion() {
    var q = questions[current], s = state[current];
    document.getElementById("q-number").textContent = "Question " + (current + 1) + " of " + questions.length;
    document.getElementById("q-marks").textContent =
        "Marks: +" + num(q.marks) + (q.negative ? "  |  Negative: -" + num(q.negative) : "  |  No negative marking");
    document.getElementById("q-text").textContent = q.text;

    var box = document.getElementById("q-options");
    box.innerHTML = "";
    q.options.forEach(function (o) {
        var label = document.createElement("label");
        label.className = "opt" + (s.selected === o[0] ? " picked" : "");

        var input = document.createElement("input");
        input.type = "radio";
        input.name = "option";
        input.value = o[0];
        input.checked = s.selected === o[0];
        input.addEventListener("change", function () {
            s.selected = o[0];
            persist(current);
            render();
        });

        var key = document.createElement("span");
        key.className = "key";
        key.textContent = o[0].toUpperCase();
        var text = document.createElement("span");
        text.textContent = o[1];

        label.appendChild(input);
        label.appendChild(key);
        label.appendChild(text);
        box.appendChild(label);
    });

    document.getElementById("btn-prev").disabled = current === 0;
}

function render() { renderQuestion(); renderPalette(); }

function goTo(i) {
    if (i < 0 || i >= questions.length) return;
    current = i;
    if (!state[i].visited) { state[i].visited = true; persist(i); }
    render();
}

function nextIndex() { return Math.min(current + 1, questions.length - 1); }

// ---------- Buttons ----------
document.getElementById("btn-save").addEventListener("click", function () {
    state[current].marked = false;
    persist(current);
    goTo(nextIndex());
    render();
});
document.getElementById("btn-mark").addEventListener("click", function () {
    state[current].marked = true;
    persist(current);
    goTo(nextIndex());
    render();
});
document.getElementById("btn-clear").addEventListener("click", function () {
    state[current].selected = null;
    state[current].marked = false;
    persist(current);
    render();
});
document.getElementById("btn-prev").addEventListener("click", function () { goTo(current - 1); });

// ---------- Submit ----------
var modal = document.getElementById("submit-modal");
document.getElementById("btn-submit").addEventListener("click", function () {
    var answered = 0, notAnswered = 0, marked = 0, notVisited = 0;
    state.forEach(function (s) {
        if (s.selected) answered++;
        else if (s.visited) notAnswered++;
        else notVisited++;
        if (s.marked) marked++;
    });
    document.getElementById("sum-answered").textContent = answered;
    document.getElementById("sum-notanswered").textContent = notAnswered;
    document.getElementById("sum-marked").textContent = marked;
    document.getElementById("sum-notvisited").textContent = notVisited;
    modal.classList.remove("hidden");
});
document.getElementById("cancel-submit").addEventListener("click", function () { modal.classList.add("hidden"); });
document.getElementById("confirm-submit").addEventListener("click", finishExam);

function stopCamera() {
    stopDeepfakeMonitoring();
    stopAudioMonitoring();
    stopObjectMonitoring();
    stopBrowserMonitoring();
    stopMonitoring();
    if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
}

function finishExam() {
    if (examForm.dataset.ending) return;
    examForm.dataset.ending = "1";
    stopCamera();
    if (document.fullscreenElement) document.exitFullscreen().catch(function () {});
    // wait (up to 3 s) for any answer still being saved, then submit
    Promise.race([
        Promise.all(pending),
        new Promise(function (resolve) { setTimeout(resolve, 3000); })
    ]).then(function () { examForm.submit(); });
}

function suspendExam() { finishExam(); }    // called by monitor.js when the risk limit is reached

// ---------- Timer ----------
function tick() {
    var left = Math.max(0, Math.round((endAt - Date.now()) / 1000));
    timerEl.textContent = pad(Math.floor(left / 3600)) + ":" + pad(Math.floor((left % 3600) / 60)) + ":" + pad(left % 60);
    timerEl.classList.toggle("low", left <= 300);
    if (left <= 0) { clearInterval(timerId); finishExam(); }
}
var timerId = setInterval(tick, 1000);
tick();

// ---------- Begin ----------
document.getElementById("begin-btn").addEventListener("click", async function () {
    initAlarm();   // allow sound to play after user click
    try {
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
        document.getElementById("cam").srcObject = stream;
    } catch (e) {
        console.error(e);
        alert("Camera and microphone access is required to take this exam.\n\nReason: " + e.name + " - " + e.message);
        return;
    }

    try { await document.documentElement.requestFullscreen(); } catch (e) { /* optional */ }

    document.getElementById("begin-overlay").classList.add("hidden");
    buildPalette();
    goTo(0);

    startMonitoring(document.getElementById("cam"));
    startBrowserMonitoring();
    startObjectMonitoring(document.getElementById("cam"));
    startAudioMonitoring(stream);
    startDeepfakeMonitoring(document.getElementById("cam"));
});