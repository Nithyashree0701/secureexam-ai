// Alarm sounds made with the Web Audio API (no sound files needed).
var alarm = { ctx: null, until: 0 };

var ALARMS = {
    notice:  { tones: [880], tone: 0.18, gap: 0,    volume: 0.12, type: "sine" },
    warning: { tones: [880, 880], tone: 0.2, gap: 0.12, volume: 0.2, type: "square" },
    final:   { tones: [660, 880, 660, 880, 660, 880], tone: 0.25, gap: 0.02, volume: 0.28, type: "square" },
    suspend: { tones: [440, 880, 440, 880, 440, 880, 440, 880], tone: 0.3, gap: 0.02, volume: 0.32, type: "square" }
};

// Call once from a click, because browsers block sound until the user interacts.
function initAlarm() {
    try {
        if (!alarm.ctx) alarm.ctx = new (window.AudioContext || window.webkitAudioContext)();
        if (alarm.ctx.state === "suspended") alarm.ctx.resume();
    } catch (e) { /* no sound available */ }
}

// True while an alarm plays, so the microphone monitor ignores its own alarm.
function alarmActive() { return Date.now() < alarm.until; }

function playAlarm(kind) {
    var def = ALARMS[kind] || ALARMS.notice;
    initAlarm();
    if (!alarm.ctx) return;

    var t = alarm.ctx.currentTime + 0.02;
    def.tones.forEach(function (freq) {
        var osc = alarm.ctx.createOscillator();
        var gain = alarm.ctx.createGain();
        osc.type = def.type;
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0, t);
        gain.gain.linearRampToValueAtTime(def.volume, t + 0.02);
        gain.gain.linearRampToValueAtTime(0, t + def.tone);
        osc.connect(gain);
        gain.connect(alarm.ctx.destination);
        osc.start(t);
        osc.stop(t + def.tone + 0.02);
        t += def.tone + def.gap;
    });

    var total = def.tones.length * (def.tone + def.gap);
    alarm.until = Date.now() + (total + 0.8) * 1000;
}