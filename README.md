# ⚓ Морской бой — Telegram Mini App (ЛР №16)

[![Tests](https://github.com/OWNER/REPOSITORY/actions/workflows/tests.yml/badge.svg)](https://github.com/OWNER/REPOSITORY/actions/workflows/tests.yml)

> Для сдачи ЛР №17 замените `OWNER/REPOSITORY` в бейдже на адрес своего GitHub-репозитория.

Мультиплеерная игра «на двоих» по WebSocket: aiohttp-сервер (сервер — единственный источник правды),
бот-лаунчер на aiogram, Mini App на чистом JS, история партий и рейтинг Эло в SQLite.

```
game.py        правила: расстановка, выстрелы, ореол, генератор флота, ИИ (без сети)
engine.py      комнаты, конечный автомат, таймеры, переподключение, реванш, рейтинг (без aiohttp — тестируется)
db.py          SQLite: игроки, партии, Эло, статистика, лидерборд
server.py      aiohttp: /ws (WebSocket), /api/*, статика, запуск бота
bot.py         /start, /stats, уведомление «ваш ход»
config.py      настройки из .env
webapp/        index.html + style.css + app.js (Mini App)
test_game.py   тесты правил          test_db.py  тесты Эло и БД
test_engine.py тесты протокола, таймеров, переподключения (с поддельным WebSocket)
```

## Быстрый старт в PyCharm

1. **File → Open** → папка проекта. **Settings → Project → Python Interpreter → Add → Virtualenv** (Python 3.11+).
2. В терминале PyCharm: `pip install -r requirements.txt`
3. Скопируйте `.env.example` в `.env`.

### Шаг A. Проверка без Telegram (2 минуты)
В `.env` поставьте `DEV_MODE=1` и `NO_BOT=1` (токен не нужен), запустите `server.py` (правый клик → Run).
Откройте **две вкладки**: `http://localhost:8080` — у каждой свой временный игрок (или явно:
`/?dev_id=1&dev_name=Аня` и `/?dev_id=2&dev_name=Боря`). Нажмите «Быстрая игра» в обеих — партия пойдёт.
Игра с другом: «Играть с другом» → «Скопировать ссылку» → откройте ссылку в другой вкладке.

### Шаг B. Настоящий Telegram
1. **@BotFather** → `/newbot` → токен в `BOT_TOKEN`; username бота → `BOT_USERNAME`.
2. **@BotFather** → `/newapp` → выберите бота, в поле URL укажите ваш https-адрес (см. п. 3),
   *short name* приложения → `APP_NAME` (нужен для ссылок `t.me/<bot>/<app>?startapp=room_<id>`).
3. Нужен публичный **https**-адрес: `cloudflared tunnel --url http://localhost:8080` или `ngrok http 8080`.
   Полученный адрес → `WEBAPP_URL`.
4. В `.env` верните `DEV_MODE=0`, `NO_BOT=0`, запустите `server.py`. В боте: `/start`, `/stats`.

> `DEV_MODE=1` отключает проверку подписи `initData` — на боевом сервере держите `0`.

### Тесты и разработка (ЛР №17)

Установите зависимости разработки и запустите полный набор:

```powershell
python -m pip install -r requirements-dev.txt
pytest --cov=game --cov=engine --cov=db --cov=bot --cov=server --cov-report=term-missing
ruff check .
```

Тесты разделены по уровням:
- `test_game.py`, `test_engine.py`, `test_db.py` — 47 исходных unit/integration-тестов игровой логики, автомата комнат и SQLite;
- `tests/test_bot_handlers.py` — тесты aiogram через `Dispatcher.feed_update` и собственную `MockedSession`, которая записывает Telegram API-вызовы и не обращается к сети;
- `tests/test_api.py` — HTTP API, валидная и поддельная Telegram `initData`, а также два WebSocket-клиента в одной комнате.

В проекте нет сторонних HTTP API и Redis: сервер использует SQLite и Telegram Bot API. Поэтому вместо фиктивных тестов несуществующего Redis/API проверяются реальные внешние границы проекта — Telegram через `MockedSession` (включая timeout, connection error, 429 и 500) и SQLite через временную БД. FSM и административных команд в этом боте нет, поэтому такие сценарии к нему неприменимы.

GitHub Actions запускает Ruff и pytest с порогом покрытия 70% на каждый push и pull request. Для запрета слияния PR при упавшем CI включите в GitHub Settings → Branches → Branch protection rule для `main` и отметьте **Require status checks to pass before merging**, затем выберите job `test`.

## Протокол (JSON, поле `type`)

Состояния комнаты: `waiting → placing → playing → finished` (реванш: `finished → placing`).
Любая ошибка клиента → `{"type":"error","message":"…","code":"…"}`, **соединение не рвётся**.

### Клиент → сервер

| type | поля | допустимо в состоянии | пример |
|---|---|---|---|
| `join` | `room?` (вход по приглашению), `private?` (комната для друга), `bot?` (игра с компьютером), `resume?` (вернуться в свою партию) | вне партии, `waiting`; при обрыве — в любом | `{"type":"join"}` · `{"type":"join","room":"aB3xYz"}` · `{"type":"join","resume":true}` |
| `place` | `ships` — 10 кораблей, каждый — список `[r,c]` | `placing` (один раз) | `{"type":"place","ships":[[[0,0],[0,1]],…]}` |
| `shot` | `r`, `c` — целые 0…9 | `playing`, только в свой ход | `{"type":"shot","r":3,"c":5}` |
| `rematch` | — | `finished` | `{"type":"rematch"}` |
| `leave` | — | любое: из очереди / выход / сдача в игре | `{"type":"leave"}` |

### Сервер → клиент

| type | поля | когда | пример |
|---|---|---|---|
| `waiting` | `room`, `private`, `invite_url?` | ждём второго игрока | `{"type":"waiting","room":"aB3xYz","private":true,"invite_url":"https://t.me/bot/app?startapp=room_aB3xYz"}` |
| `placing` | `opponent`, `room`, `rated`, `vs_bot` | соперник найден / реванш | `{"type":"placing","opponent":"Боря","rated":true,"vs_bot":false,"room":"aB3xYz"}` |
| `placed` / `opponent_placed` | — | расстановка принята / соперник готов | `{"type":"placed"}` |
| `start` | `your_turn`, `turn_seconds`, `turn_left` | обе расстановки приняты | `{"type":"start","your_turn":true,"turn_seconds":30,"turn_left":30}` |
| `shot` | `r`,`c`,`result` (`miss`/`hit`/`sunk`), `sunk` (клетки), `halo` (ореол), `auto`, `by` (`me`/`opponent`), `your_turn`, `turn_left`, `left_me`, `left_opp` | после каждого выстрела (в т.ч. автоматического по таймеру) | `{"type":"shot","r":3,"c":5,"result":"hit","by":"me","your_turn":true,…}` |
| `game_over` | `win`, `reason` (`win`/`timeout`/`leave`/`disconnect`), `opponent_ships`, `rating?{value,delta}`, `rated`, `duration`, `moves` | конец партии — **только здесь** приходит расстановка соперника | `{"type":"game_over","win":true,"reason":"win","opponent_ships":[…],"rating":{"value":1016,"delta":16}}` |
| `state` | полное состояние: `state`, `ships`, `my_board`, `enemy_board` (только известные клетки), `your_turn`, `turn_left`, `left_me`, `left_opp`, … | в ответ на `join` при возврате в партию | `{"type":"state","state":"playing","turn_left":12.4,…}` |
| `opponent_status` | `connected`, `left` (секунд до тех. поражения) | соперник пропал / вернулся | `{"type":"opponent_status","connected":false,"left":60}` |
| `rematch_offer` / `rematch_waiting` / `opponent_left` | — | согласование реванша | |
| `no_game` / `left` / `room_expired` | — | нет активной партии / вы вышли / приглашение устарело | |
| `error` | `message`, `code` (`room_unavailable` — комната заполнена/устарела) | любая ошибка клиента | `{"type":"error","message":"Сейчас не ваш ход","code":"bad_request"}` |

HTTP: `GET /api/leaderboard` — топ-20; `GET /api/me?initData=…` — статистика и последние партии.

## Что где реализовано (критерии)

| № | Требование | Где |
|---|---|---|
| 1–4 | правила на сервере, автомат, валидация, нельзя играть с собой, 10+ тестов, протокол | `game.py`, `engine.py` (`_dispatch`, `join`), `test_*.py` (47 тестов), таблицы выше |
| 5 | быстрая игра: очередь, счётчик времени, «Отмена» | `Manager._quick_search`, экран ожидания |
| 6 | игра с другом, `startapp=room_<id>`, комната заполнена / старше 10 мин | `_join_by_invite`, `ROOM_TTL`, экран «Не получилось войти» |
| 7 | `/start`, `/stats` | `bot.py` |
| 8 | расстановка: поворот (кнопка и двойной тап), красная подсветка, «🎲 Случайно», `MainButton` «Готов» | `app.js` |
| 9 | игровой экран: два поля, чей ход, имя, счётчики, анимации, `HapticFeedback` | `app.js`, `style.css` |
| 10 | итог, расстановка соперника только сейчас, реванш, «В меню» | `Manager.finish`, `rematch` |
| 11 | таймер хода 30 с на сервере, автовыстрел, 3 пропуска → поражение | `_turn_timer`, `_on_turn_timeout` |
| 12 | переподключение 1,2,4… с, полное состояние, «Соперник переподключается… N с», 60 с → тех. поражение | `connect()` в `app.js`, `_attach`, `_snapshot`, `_grace` |
| 13 | уведомление «ваш ход» ботом | `_maybe_notify` → `bot.notify_your_turn` |
| 14 | история партий, Эло (1000, K=32, только быстрые), лидерборд топ-20 | `db.py`, экран «Лидерборд» |
| +2 | бот-соперник (охота «в шахматном порядке», добивание по соседним клеткам) | `ComputerAI` в `game.py`, кнопка «Игра с компьютером» |

**Не сделано:** масштабирование на 2 экземпляра (Redis + Pub/Sub + Caddy). Комнаты хранятся в памяти одного процесса,
поэтому запускайте один экземпляр сервера. Партии с компьютером в историю и рейтинг не записываются.

## Как собрать материалы для отчёта

* **Партия с двух устройств** — телефон + Telegram Desktop (или две вкладки в DEV_MODE) от приглашения до победы.
* **Тест читерства** — откройте DevTools → Network → WS → сообщения (в браузере в DEV_MODE; в Telegram Desktop DevTools включаются
  в *Settings → Advanced → Experimental → Enable webview inspection*). Покажите, что до `game_over` в кадрах нет расстановки соперника.
  Затем в консоли вне своего хода: `__battleship.send({type:"shot", r:0, c:0})` — придёт `error: "Сейчас не ваш ход"`, соединение живо.
* **Тест обрыва** — выключите интернет на 20 с посреди партии, включите: клиент сам переподключится и получит `state`;
  у соперника на это время будет «Соперник переподключается… N с».
* **Лидерборд и `/stats`** — скриншоты после нескольких быстрых партий.

## Ответы на контрольные вопросы (кратко)

1. **WebSocket vs HTTP.** HTTP — «запрос-ответ», сервер не может сам написать клиенту; polling медленный и расточительный.
   WebSocket — постоянное двустороннее соединение. *Heartbeat* (ping/pong) быстро выявляет «мёртвое» соединение (свернули приложение, пропала сеть).
2. **Authoritative server.** Правила и состояние живут на сервере, клиент присылает лишь намерение. Если отправить поле соперника целиком —
   его увидит любой в DevTools → Network → WS, и игра теряет смысл.
3. **initData.** Браузерный WebSocket не умеет заголовки → `initData` в query (`/ws?initData=…`) или первым сообщением. Подпись проверяется до начала игры,
   иначе можно выдать себя за другого пользователя.
4. **Автомат.** `waiting → placing → playing → finished`; каждое сообщение допустимо только в своём состоянии (`shot` при `placing` — ошибка),
   иначе возможны нарушения правил (стрельба до расстановки, двойная расстановка).
5. **Переподключение.** Сервер узнаёт игрока по `user_id` из проверенной `initData` и шлёт `state` целиком: своё поле, известные клетки поля соперника, чей ход, остаток таймера.
6. **Таймер на сервере.** Клиенту нельзя доверять (можно остановить таймер, свернуть приложение); сервер — единственный арбитр времени, клиент лишь рисует отсчёт.
7. **Два экземпляра.** Комнаты в памяти процесса не видны другому процессу: игроки на разных экземплярах не найдут друг друга.
   Redis хранит общее состояние, Pub/Sub пересылает сообщения между экземплярами.
8. **Эло.** Ожидаемый результат `E = 1/(1+10^((Rb−Ra)/400))`, новый рейтинг `R' = R + K·(S − E)`; победа над сильным даёт больше очков.
   Партии с друзьями не учитываются: друзья могут «накручивать» рейтинг, договариваясь о результате.
