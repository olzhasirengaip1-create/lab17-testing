# Лабораторная работа №17 — тестирование бота

## Что уже подготовлено

- Тесты парсинга платёжного payload и хранилища.
- Тесты команд `/buy`, pre-checkout и successful payment через `Dispatcher.feed_update`.
- `MockedSession`: тесты не отправляют реальные запросы в Telegram.
- Проверка неактивного товара, неверной цены, неизвестного payload и повторной покупки.
- Исправление двойного списания: повторный платёж за уже купленный курс возвращается через `RefundStarPayment`.
- GitHub Actions: `ruff check` и `pytest` с порогом покрытия 70%.

## Запуск на Windows (PowerShell)

Откройте папку `starter` в PyCharm, затем в терминале выполните:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
pytest
ruff check .
```

Если PowerShell запрещает активацию окружения, выполните в текущем окне:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## GitHub

1. Создайте репозиторий на GitHub.
2. Загрузите содержимое папки `starter` (не сам ZIP).
3. После `push` откройте вкладку **Actions** и проверьте запуск workflow.
4. В настройках репозитория откройте **Settings → Branches** и добавьте branch protection для `main`, потребовав успешный статус проверки `test`.

## Важно про оставшуюся часть задания

В исходном архиве преподаватель дал только заготовку магазина `app/shop.py`. В задании также требуется тестировать ваш собственный проект из ЛР №8–16: минимум 15 unit-тестов, 8 тестов обработчиков, 4 теста внешних сервисов и 6 тестов HTTP API Mini App. Их нельзя честно написать без исходников конкретного бота/API. Не выдавайте тесты магазина за тесты Mini App. Добавьте свой проект в этот репозиторий и адаптируйте тесты под его реальные функции и маршруты.
