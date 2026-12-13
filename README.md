# Лавка

Плагин OctoPrint для домашней мастерской: живая камера, очередь моделей, публичная витрина и Telegram.

- Вкладка OctoPrint: камера, прогресс, температура, очередь с контактами (только для хозяина).
- Публичный сервер `lavka_public.py` (порт 8788): MJPEG-поток, статус принтера, форма заказа (пластик, цвет, доставка), кнопка «Хочу такое же» без очереди и личных данных.
- `lavka_telegram.py`: после /start бот пишет о своей модели, шлёт снимок и таймлапс. Гости видят статус, снимок и живую страницу, без очереди и контактов. Кнопка «Хочу себе такое» копирует модель, которая сейчас печатается. Пауза, продолжение и отмена — только у хозяина.
- Оплата звёздами Telegram только после статуса «готово» и до отправки. Цена — целое `stars_price` в настройках плагина (файл `lavka-data/stars_price.txt`). Пока число меньше 1, счёт не уходит. 1 звезда — единица XTR по курсу Telegram, реальное число ставит хозяин. Карты Stripe ждут provider token из BotFather → Payments; для звёзд этот токен пустой.

Данные в `/opt/stacks/octoprint/lavka-data/` (или `/octoprint/lavka-data` в контейнере): `queue.json`, `materials.json`, `public_status.json`, `events.json`, `stars_price.txt`, `telegram.env`.

Токен бота: создайте у @BotFather, сохраните в `lavka-data/telegram.env` как `LAVKA_TELEGRAM_TOKEN=...` (chmod 600) или в настройках плагина. Без токена `lavka-telegram.service` сразу завершается.

Сервисы пользователя: `lavka-public.service`, `lavka-telegram.service`.

Репозиторий: https://github.com/MagickWorldss/OctoPlugin

Лицензия: AGPL-3.0-or-later.