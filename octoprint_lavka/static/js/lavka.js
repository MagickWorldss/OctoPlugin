$(function () {
    function LavkaViewModel(parameters) {
        var self = this;
        self.temperature = parameters[0];
        self.printer = parameters[1];
        self.streamUrl = ko.observable("/webcam/?action=stream");
        self.fullscreenLabel = ko.observable("На весь экран");

        self.title = ko.pureComputed(function () {
            return self.printer.filedisplay() || self.printer.filename() || "Стол свободен";
        });

        self.progressLabel = ko.pureComputed(function () {
            var value = Number(self.printer.progress());
            if (!isFinite(value)) {
                return "Нет задания";
            }
            return Math.round(value) + "%";
        });

        self.progressWidth = ko.pureComputed(function () {
            var value = Number(self.printer.progress());
            if (!isFinite(value)) {
                return "0%";
            }
            return Math.max(0, Math.min(100, value)) + "%";
        });

        self.toggleFullscreen = function () {
            var node = document.getElementById("lavka_stage");
            if (!node) {
                return;
            }
            var active = document.fullscreenElement || document.webkitFullscreenElement;
            if (!active) {
                var request = node.requestFullscreen || node.webkitRequestFullscreen;
                if (request) {
                    request.call(node);
                }
            } else {
                var exit = document.exitFullscreen || document.webkitExitFullscreen;
                if (exit) {
                    exit.call(document);
                }
            }
        };

        self.reloadStream = function () {
            self.streamUrl("/webcam/?action=stream&t=" + Date.now());
        };

        document.addEventListener("fullscreenchange", function () {
            var active = document.fullscreenElement || document.webkitFullscreenElement;
            self.fullscreenLabel(active ? "Свернуть" : "На весь экран");
        });
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: LavkaViewModel,
        dependencies: ["temperatureViewModel", "printerStateViewModel"],
        elements: ["#tab_plugin_lavka"]
    });
});
