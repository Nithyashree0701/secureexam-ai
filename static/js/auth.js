// Show / hide password
document.querySelectorAll(".toggle-pw").forEach(function (btn) {
    btn.addEventListener("click", function () {
        var input = btn.parentElement.querySelector("input");
        var show = input.type === "password";
        input.type = show ? "text" : "password";
        btn.textContent = show ? "Hide" : "Show";
    });
});

var pw = document.getElementById("password");
var confirmPw = document.getElementById("confirm_password");
var meter = document.getElementById("strength");
var label = document.getElementById("strength-label");
var matchMsg = document.getElementById("match-msg");
var form = document.getElementById("register-form");
var names = ["", "Weak", "Fair", "Good", "Strong"];

var checks = {
    length: function (v) { return v.length >= 8; },
    upper:  function (v) { return /[A-Z]/.test(v); },
    lower:  function (v) { return /[a-z]/.test(v); },
    number: function (v) { return /\d/.test(v); },
    special: function (v) { return /[^A-Za-z0-9\s]/.test(v); },
    space:  function (v) { return v.length > 0 && !/\s/.test(v); }
};

function evaluate() {
    var v = pw.value, met = 0, all = true;
    Object.keys(checks).forEach(function (rule) {
        var ok = checks[rule](v);
        var li = document.querySelector('[data-rule="' + rule + '"]');
        if (li) li.classList.toggle("met", ok);
        if (ok) met++; else all = false;
    });

    var level = 0;
    if (v.length > 0) {
        if (met <= 3) level = 1;
        else if (met <= 5) level = 2;
        else level = v.length >= 12 ? 4 : 3;
    }
    meter.dataset.level = level;
    label.textContent = names[level];
    return all;
}

// Email format check
var emailInput = document.getElementById("email");
var emailMsg = document.getElementById("email-msg");
var emailPattern = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$/;

function checkEmail() {
    var v = emailInput.value.trim();
    if (!v) {
        if (emailMsg) { emailMsg.textContent = ""; emailMsg.className = "match-msg"; }
        return false;
    }
    var ok = emailPattern.test(v) && v.indexOf("..") === -1;
    if (emailMsg) {
        emailMsg.textContent = ok ? "Email format looks good." : "Enter a valid email, for example name@example.com.";
        emailMsg.className = "match-msg " + (ok ? "ok" : "bad");
    }
    return ok;
}

if (emailInput) {
    emailInput.addEventListener("input", checkEmail);
    emailInput.addEventListener("blur", checkEmail);

    var authForm = emailInput.closest("form");
    authForm.addEventListener("submit", function (e) {
        if (!checkEmail()) {
            e.preventDefault();
            emailInput.focus();
        }
    });
}

function checkMatch() {
    if (!confirmPw.value) { matchMsg.textContent = ""; matchMsg.className = "match-msg"; return false; }
    var same = confirmPw.value === pw.value;
    matchMsg.textContent = same ? "Passwords match." : "Passwords do not match.";
    matchMsg.className = "match-msg " + (same ? "ok" : "bad");
    return same;
}

if (pw && form) {
    pw.addEventListener("input", function () { evaluate(); checkMatch(); });
    confirmPw.addEventListener("input", checkMatch);

    form.addEventListener("submit", function (e) {
        if (!evaluate()) {
            e.preventDefault();
            pw.focus();
            label.textContent = "Please meet all password requirements.";
            return;
        }
        if (!checkMatch()) {
            e.preventDefault();
            confirmPw.focus();
        }
    });
}