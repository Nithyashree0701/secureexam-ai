// Adds the CSRF token to every POST form and every same-site fetch() that changes data.
(function () {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (!meta) return;
    var token = meta.getAttribute("content");

    // 1) fetch(): add the X-CSRFToken header
    var originalFetch = window.fetch;
    window.fetch = function (input, init) {
        init = init || {};
        var url = typeof input === "string" ? input : (input && input.url) || "";
        var method = (init.method || (input && input.method) || "GET").toUpperCase();
        var sameSite = (url.charAt(0) === "/" && url.charAt(1) !== "/") || url.indexOf(location.origin) === 0;

        if (sameSite && ["GET", "HEAD", "OPTIONS"].indexOf(method) === -1) {
            var headers = new Headers(init.headers || {});
            headers.set("X-CSRFToken", token);
            init.headers = headers;
        }
        return originalFetch.call(this, input, init);
    };

    // 2) forms: add a hidden csrf_token field to every POST form
    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("form").forEach(function (form) {
            if ((form.getAttribute("method") || "get").toLowerCase() !== "post") return;
            if (form.querySelector('input[name="csrf_token"]')) return;
            var input = document.createElement("input");
            input.type = "hidden";
            input.name = "csrf_token";
            input.value = token;
            form.appendChild(input);
        });
    });
})();