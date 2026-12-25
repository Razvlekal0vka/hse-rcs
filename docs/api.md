# API

Браузер работает по HTTPS. Изменяющие запросы идут через `POST /api` с заголовком `X-Fleet: 1` и JSON-полем `action`. Сессия хранится в cookie `rcs_session` с флагами Secure, HttpOnly и SameSite Strict.

`GET /api/robots/{id}` возвращает доступное состояние робота. Чужой робот даёт 404.

Живые обновления и команды пульта идут через `wss://…/live`. Робот подключается к `wss://…/robot` с заголовком `Authorization: Bearer <ключ>`.

## Действия POST /api

| action | Назначение |
|---|---|
| login, logout | Вход и выход |
| state | Текущее состояние доступных роботов |
| users, user | Список и сохранение пользователей |
| register, rotate, status, retire | Регистрация робота, ключ, статус, вывод из эксплуатации |
| versions, configure | История и сохранение конфигурации |
| scenario, simulate | Сценарий и запуск симулятора |
| history | Телеметрия за период |
| incidents, transition | Инциденты и смена статуса |
| audit, commands | Журнал действий и команд |
| report, csv | Отчёт за период |
| take, release, beat, drive, stop, estop, reset, mode | Управление через `/live` |

Права проверяются на сервере при каждом запросе. Наблюдатель не меняет конфигурацию. Оператор без назначения не видит робота.
