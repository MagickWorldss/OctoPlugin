$(function () {
    function LavkaViewModel(parameters) {
        var self = this;
        self.temperature = parameters[0];
        self.printer = parameters[1];
        self.settingsViewModel = parameters[2];
        self.orders = ko.observableArray([]);
        self.printed = ko.observableArray([]);
        self.streamUrl = ko.observable("/webcam/?action=stream");
        self.fullscreenLabel = ko.observable("Full screen");
        self.ui = {
            en: {printed: "Printed", printed_help: "Add a photo and the item price without shipping. The piece then shows on the public page.", printed_empty: "No printed pieces yet.", title_ph: "Title", price_ph: "Price, €, without shipping", note_ph: "Short note", photo: "Photo", model_file: "STL or 3MF, if you still have the file", publish: "Publish", refresh: "Refresh picture", queue: "Queue", queue_empty: "Empty", mark_printing: "This is printing", money: "Money arrived", shipped: "Shipped", delivered: "Delivered", remove: "Remove", full: "Full screen", collapse: "Exit full screen", idle: "Table is free", published: "On the shelf: ", fail: "Could not publish", status_accepted: "accepted", status_printing: "sent to print", status_printed: "printed", status_paid: "paid", status_shipped: "shipped", status_delivered: "delivered", status_cancelled: "cancelled", download: "Download"},
            lt: {printed: "Jau atspausdinta", printed_help: "Įdėkite nuotrauką ir gaminio kainą be pristatymo. Daiktas atsiras viešame puslapyje.", printed_empty: "Dar nėra atspausdintų daiktų.", title_ph: "Pavadinimas", price_ph: "Kaina, €, be pristatymo", note_ph: "Trumpai", photo: "Nuotrauka", model_file: "STL arba 3MF, jei failas dar yra", publish: "Paskelbti", refresh: "Atnaujinti vaizdą", queue: "Eilė", queue_empty: "Tuščia", mark_printing: "Tai spausdinama", money: "Pinigai gauti", shipped: "Išsiųsta", delivered: "Pristatyta", remove: "Pašalinti", full: "Visas ekranas", collapse: "Sumažinti", idle: "Stalas laisvas", published: "Vitrinoje: ", fail: "Nepavyko paskelbti", status_accepted: "priimta", status_printing: "išsiųsta spausdinti", status_printed: "atspausdinta", status_paid: "apmokėta", status_shipped: "išsiųsta", status_delivered: "pristatyta", status_cancelled: "atšaukta", download: "Atsisiųsti"},
            ru: {printed: "Уже напечатано", printed_help: "Фото и цена изделия без доставки. Вещь появится на странице. Доставку выберет покупатель.", printed_empty: "Пока ничего нет.", title_ph: "Название", price_ph: "Цена, €, без доставки", note_ph: "Коротко", photo: "Фото", model_file: "STL или 3MF, если файл ещё есть", publish: "Опубликовать", refresh: "Обновить картинку", queue: "Очередь", queue_empty: "Пусто", mark_printing: "Это печатается", money: "Деньги пришли", shipped: "Отправлено", delivered: "Доставлено", remove: "Убрать", full: "На весь экран", collapse: "Свернуть", idle: "Стол свободен", published: "На витрине: ", fail: "Не вышло опубликовать", status_accepted: "принят", status_printing: "отправлен в печать", status_printed: "напечатан", status_paid: "оплачено", status_shipped: "отправлено", status_delivered: "доставлено", status_cancelled: "отменено", download: "Скачать"}
        };

        self.displayName = ko.pureComputed(function () {
            var settings = self.settingsViewModel.settings;
            var plugin = settings && settings.plugins && settings.plugins.lavka;
            var name = plugin && plugin.display_name ? plugin.display_name() : "";
            return name || "Lavka";
        });

        self.language = ko.pureComputed(function () {
            var settings = self.settingsViewModel.settings;
            var plugin = settings && settings.plugins && settings.plugins.lavka;
            var value = plugin && plugin.ui_language ? plugin.ui_language() : "en";
            return self.ui[value] ? value : "en";
        });

        self.title = ko.pureComputed(function () {
            return self.printer.filedisplay() || self.printer.filename() || self.ui[self.language()].idle;
        });

        self.progressLabel = ko.pureComputed(function () {
            var value = Number(self.printer.progress());
            if (!isFinite(value)) {
                return "No job";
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

        self.statusText = function (order) {
            var pack = self.ui[self.language()];
            var key = "status_" + (order.status_key || "");
            return pack[key] || order.status_label || "";
        };

        self.applyLanguage = function () {
            var pack = self.ui[self.language()];
            var root = document.getElementById("tab_plugin_lavka");
            if (!root) {
                return;
            }
            root.querySelectorAll("[data-i18n]").forEach(function (node) {
                var key = node.getAttribute("data-i18n");
                if (pack[key]) {
                    node.textContent = pack[key];
                }
            });
            root.querySelectorAll("[data-i18n-placeholder]").forEach(function (node) {
                var key = node.getAttribute("data-i18n-placeholder");
                if (pack[key]) {
                    node.setAttribute("placeholder", pack[key]);
                }
            });
            var active = document.fullscreenElement || document.webkitFullscreenElement;
            self.fullscreenLabel(active ? pack.collapse : pack.full);
            var link = document.getElementById("tab_plugin_lavka_link");
            var settings = self.settingsViewModel.settings;
            var plugin = settings && settings.plugins && settings.plugins.lavka;
            var show = !plugin || !plugin.show_navbar_tab || plugin.show_navbar_tab();
            if (link) {
                link.style.display = show ? "" : "none";
            }
        };

        self.refreshOrders = function () {
            OctoPrint.simpleApiGet("lavka").done(function (data) {
                self.orders((data && data.orders) || []);
                self.printed((data && data.printed) || []);
                self.applyLanguage();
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

        self.deletePrinted = function (item) {
            OctoPrint.simpleApiCommand("lavka", "delete_printed", {id: item.id}).done(self.refreshOrders);
        };

        self.onDataUpdaterPluginMessage = function (plugin, data) {
            if (plugin !== "lavka" || !data || data.type !== "order") {
                return;
            }
            if (window.PNotify && data.text) {
                new PNotify({title: "Lavka", text: data.text, type: "info"});
            }
            self.refreshOrders();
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
                        var pack = self.ui[self.language()];
                        result.textContent = payload && payload.title ? (pack.published + payload.title) : pack.publish;
                        self.refreshOrders();
                    }).fail(function (xhr) {
                        var message = self.ui[self.language()].fail;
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
            var pack = self.ui[self.language()];
            self.fullscreenLabel(active ? pack.collapse : pack.full);
        });
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: LavkaViewModel,
        dependencies: ["temperatureViewModel", "printerStateViewModel", "settingsViewModel"],
        elements: ["#tab_plugin_lavka"]
    });
});
