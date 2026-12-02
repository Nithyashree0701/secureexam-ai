var live = { soundOn: false, pending: null, flagged: {} };
var STAGE_NAMES = ["Normal", "Warning", "Final warning", "Ending"];

function pillClass(stage) { return "pill " + (stage === 0 ? "ok" : stage === 1 ? "warn" : "bad"); }

function renderLive(data) {
    var box = document.getElementById("live-list");
    box.textContent = "";
    if (!data.live.length) { box.textContent = "No candidates are taking an exam right now."; return; }

    data.live.forEach(function (a) {
        var row = document.createElement("div");
        row.className = "check-item";

        var left = document.createElement("span");
        var link = document.createElement("a");
        link.href = "/admin/attempt/" + a.id;
        link.textContent = a.name;
        left.appendChild(link);
        left.appendChild(document.createTextNode(a.exam ? " \u00b7 " + a.exam : ""));

        var right = document.createElement("span");
        right.textContent = a.count + " violations \u00b7 risk " + a.risk + " ";
        var pill = document.createElement("span");
        pill.className = pillClass(a.stage);
        pill.textContent = STAGE_NAMES[a.stage];
        right.appendChild(pill);

        row.appendChild(left);
        row.appendChild(right);
        box.appendChild(row);
    });
}

function showAlert(text) {
    var el = document.getElementById("live-alert");
    el.textContent = text + " Reload the page to update the table.";
    el.classList.remove("hidden");
}

async function pollAlerts() {
    try {
        var response = await fetch("/admin/api/alerts", { credentials: "same-origin" });
        if (!response.ok) return;
        var data = await response.json();
        renderLive(data);

        var raised = null;
        if (live.pending !== null && data.pending_suspended > live.pending) {
            raised = "suspend";
            showAlert("A candidate's exam was suspended automatically.");
        }
        live.pending = data.pending_suspended;

        data.live.forEach(function (a) {
            if (a.stage >= 2 && !live.flagged[a.id]) {
                live.flagged[a.id] = true;
                if (!raised) { raised = "final"; showAlert(a.name + " has reached a final warning."); }
            }
        });
        if (raised && live.soundOn) playAlarm(raised);
    } catch (e) { /* try again at the next poll */ }
}

document.getElementById("alarm-toggle").addEventListener("click", function () {
    live.soundOn = !live.soundOn;
    if (live.soundOn) { initAlarm(); playAlarm("warning"); }
    this.textContent = live.soundOn ? "Alarm sound on" : "Enable alarm sound";
});

pollAlerts();
setInterval(pollAlerts, 10000);