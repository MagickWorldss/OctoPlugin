$(function () {
    function LavkaViewModel(parameters) {
        var self = this;
        self.temperature = parameters[0];
        self.printer = parameters[1];
        self.settingsViewModel = parameters[2];
        self.orders = ko.observableArray([]);
        self.streamUrl = ko.observable("/webcam/?action=stream");
        self.fullscreenLabel = ko.observable("На весь экран");

        self.displayName = ko.pureComputed(function () {
            var settings = self.settingsViewModel.settings;
            var plugin = settings && settings.plugins && settings.plugins.lavka;
            var name = plugin && plugin.display_name ? plugin.display_name() : "";
            return name || "Лавка";
        });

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

        self.refreshOrders = function () {
            OctoPrint.simpleApiGet("lavka").done(function (data) {
                self.orders((data && data.orders) || []);
            });
        };

        self.markOrder = function (order) {
            OctoPrint.simpleApiCommand("lavka", "mark", {id: order.id}).done(self.refreshOrders);
        };

        self.markPaid = function (order) {
            OctoPrint.simpleApiCommand("lavka", "paid", {id: order.id}).done(self.refreshOrders);
        };

        self.markShipped = function (order) {
            OctoPrint.simpleApiCommand("lavka", "ship", {id: order.id}).done(self.refreshOrders);
        };

        self.markDelivered = function (order) {
            OctoPrint.simpleApiCommand("lavka", "deliver", {id: order.id}).done(self.refreshOrders);
        };

        self.onAfterBinding = function () {
            self.refreshOrders();
            setInterval(self.refreshOrders, 15000);
            var save = document.getElementById("lavka-showcase-save");
            if (save) {
                save.addEventListener("click", function () {
                    var data = new FormData();
                    data.append("title", document.getElementById("lavka-showcase-title").value);
                    data.append("price", document.getElementById("lavka-showcase-price").value);
                    data.append("note", document.getElementById("lavka-showcase-note").value);
                    var photo = document.getElementById("lavka-showcase-photo").files[0];
                    var model = document.getElementById("lavka-showcase-model").files[0];
                    if (photo) data.append("photo", photo);
                    if (model) data.append("model", model);
                    var result = document.getElementById("lavka-showcase-result");
                    $.ajax({
                        url: "/plugin/lavka/showcase",
                        method: "POST",
                        data: data,
                        processData: false,
                        contentType: false,
                        headers: OctoPrint.getRequestHeaders()
                    }).done(function (payload) {
                        result.textContent = payload && payload.title ? ("На витрине: " + payload.title) : "Готово";
                    }).fail(function (xhr) {
                        var message = "Не вышло опубликовать";
                        try {
                            message = (xhr.responseJSON && xhr.responseJSON.error) || message;
                        } catch (e) {}
                        result.textContent = message;
                    });
                });
            }
        };

        document.addEventListener("fullscreenchange", function () {
            var active = document.fullscreenElement || document.webkitFullscreenElement;
            self.fullscreenLabel(active ? "Свернуть" : "На весь экран");
        });
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: LavkaViewModel,
        dependencies: ["temperatureViewModel", "printerStateViewModel", "settingsViewModel"],
        elements: ["#tab_plugin_lavka"]
    });
});
