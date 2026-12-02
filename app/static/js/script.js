document.addEventListener("DOMContentLoaded", function () {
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
