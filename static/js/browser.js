// Browser activity monitoring. Load this AFTER monitor.js.
Object.assign(MESSAGES, {
    TAB_SWITCH: "You left the exam tab. This has been recorded.",
    WINDOW_BLUR: "The exam window lost focus. Please stay on the exam.",
    FULLSCREEN_EXIT: "You left full-screen mode. Please return to full screen.",
    COPY_PASTE: "Copy and paste are not allowed during the exam.",
    RIGHT_CLICK: "The right-click menu is disabled during the exam.",
    DEVTOOLS_SHORTCUT: "Developer tools shortcuts are not allowed during the exam."
});

var browserActive = false;
var browserLast = {};
var BROWSER_COOLDOWN_MS = 3000;

function browserEvent(type) {
    if (!browserActive) return;
    var now = Date.now();
    if (browserLast[type] && now - browserLast[type] < BROWSER_COOLDOWN_MS) return;
    browserLast[type] = now;
    report(type);   // from monitor.js: shows the warning and saves the violation
}

function onVisibility() {
    if (document.hidden) browserEvent("TAB_SWITCH");
}

function onBlur() {
    // A tab switch also blurs the window, so only count blur while the page is still visible
    if (!document.hidden) browserEvent("WINDOW_BLUR");
}

function onFullscreenChange() {
    if (!browserActive) return;
    var overlay = document.getElementById("fullscreen-overlay");
    if (!document.fullscreenElement) {
        browserEvent("FULLSCREEN_EXIT");
        if (overlay) overlay.classList.remove("hidden");
    } else if (overlay) {
        overlay.classList.add("hidden");
    }
}

function onBlockedAction(type) {
    return function (e) {
        if (!browserActive) return;
        e.preventDefault();
        browserEvent(type);
    };
}

function onKeyDown(e) {
    if (!browserActive) return;
    var key = e.key.toLowerCase();
    var ctrl = e.ctrlKey || e.metaKey;
    var devtools = e.key === "F12" ||
        (ctrl && e.shiftKey && ["i", "j", "c"].indexOf(key) !== -1) ||
        (ctrl && key === "u");
    if (devtools) {
        e.preventDefault();
        browserEvent("DEVTOOLS_SHORTCUT");
    }
}

function startBrowserMonitoring() {
    browserActive = true;
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("blur", onBlur);
    document.addEventListener("fullscreenchange", onFullscreenChange);
    document.addEventListener("copy", onBlockedAction("COPY_PASTE"));
    document.addEventListener("cut", onBlockedAction("COPY_PASTE"));
    document.addEventListener("paste", onBlockedAction("COPY_PASTE"));
    document.addEventListener("contextmenu", onBlockedAction("RIGHT_CLICK"));
    document.addEventListener("keydown", onKeyDown);

    var back = document.getElementById("fullscreen-return");
    if (back) {
        back.addEventListener("click", function () {
            document.documentElement.requestFullscreen().catch(function () {});
        });
    }
}

function stopBrowserMonitoring() {
    browserActive = false;
}