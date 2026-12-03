document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-progress-width]").forEach(function (bar) {
        const width = Number(bar.dataset.progressWidth);
        if (Number.isFinite(width)) {
            bar.style.width = Math.max(0, Math.min(width, 100)) + "%";
        }
    });

    // Keep phone inputs numeric on browsers without full pattern enforcement.
    document.querySelectorAll('input[type="tel"]').forEach(function (input) {
        input.addEventListener("input", function () {
            this.value = this.value.replace(/[^0-9]/g, "");
        });
    });

    // Auto-dismiss success flashes after a few seconds.
    document.querySelectorAll(".alert-success").forEach(function (alert) {
        window.setTimeout(function () {
            if (window.bootstrap && window.bootstrap.Alert) {
                window.bootstrap.Alert.getOrCreateInstance(alert).close();
            }
        }, 5000);
    });
});
