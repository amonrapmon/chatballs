# Chatballs RC1: подготовка Operator OAuth к пилоту

**Это инструкции владельцу, не автоматический rollout.** DKD companion:
[Draft PR #200](https://github.com/amonrapmon/dkd-platform/pull/200).
В этой ветке OAuth по умолчанию выключен; API Connector, Native Mirror, Green,
действующие транспорты, тома и роли не перенастраиваются.

## Инвентаризация и условия остановки

1. Установите фактический Git SHA или происхождение текущего образа, имя проекта,
   полный порядок Compose-файлов (включая настройки владельца), расположение
   env-файлов, имена сервисов и томов. Выполняйте `docker compose config -q`,
   `docker compose config --services`, `docker compose config --volumes` и
   `docker compose ps` только с теми же `-p`, `--project-directory`, `-f`
   и env-файлом, что используются на действующей инсталляции. Не выгружайте
   полный результат `config` или `inspect`: он может содержать секреты.
   Канонический RC имеет сервисы `init` (Django migrate), `backend-app`,
   `backend-platform`, `worker`, `worker-events`, `frontend`, `gateway`,
   `postgres`, `redis`; это не предположение о фактической инсталляции.
2. Сравните идентичность проекта, PG-кластера, role, Redis и всех volume mounts
   действующей и кандидатной конфигурации. Не менять их в этом пилоте.
   Убедитесь, что CD/updater не заменит файл или образ параллельно с ручным
   обслуживанием. Если база/схема/роль или точная последовательность compose
   не установлены, остановитесь, не запускайте `init`.
3. Сохраните конфигурацию и точные image ID/digest всех заменяемых контейнеров.
   Пометьте локальные образы отдельными rollback-тегами или сохраните
   `docker image save` на носитель с ограниченным доступом. Проверяйте
   свободное место заранее. Закрытое резервное копирование должно включать
   согласованный PostgreSQL backup (включая роли и необходимые extensions),
   Redis persistence и тома ключей, медиа, TLS и остальных настроек. Сверьте
   восстановление на изолированном стенде. Не переносите пароль/ключи в команды,
   чаты или логи. Не копируйте работающий PG data directory обычным tar.
4. Допустимая исходная ревизия для проверенного пути миграции: `0c100fd2`.
   Получите точный SHA из [Draft PR #52](https://github.com/amonrapmon/chatballs/pull/52)
   и собирайте неизменяемые локальные теги из отдельного Git worktree
   **без** запуска второго стека. Перенесите только ссылки на собранные
   образы в копию фактических Compose-файлов. Не заменяйте ими определения
   сервисов/томов инсталляции и не используйте `compose.override.yaml` вслепую:
   исходный overlay добавляет build-настройки и сеть для коннектора.
   Сборка не должна останавливать действующие контейнеры.

## Очередность обновления

- На первом запуске оставьте `CHATBALLS_OPERATOR_OAUTH=false`. После сверки
  backup и запланированного окна согласуйте выведение пишущих процессов из работы
  на время миграции. Запускайте **одну** штатную задачу миграции под прежней
  migration role. Для подтверждённого канонического сервиса: в существующем
  проекте `docker compose run --rm --no-deps init`, после проверки здоровья
  действующих PG/Redis и выбора нового backend-образа. Код выхода должен быть 0;
  повторный `migrate --noinput` не должен ничего применять. Не удаляйте volumes,
  не перезапускайте PostgreSQL/Redis без необходимости и не меняйте пароли.
- Создайте заново только подтверждённые application/worker-контейнеры, используя
  тот же список файлов и тот же проект. Проверьте native login, health/live,
  внутренний readiness, доступ оператора к существующему диалогу и статус
  действующих API Connector / Native Mirror, не отправляя тестовые сообщения
  существующим клиентам. Убедитесь, что transport credentials и маршруты
  сохранились. На ошибке миграции или на регрессии остановитесь до регистрации
  приложения.
- После проверки TLS, ingress и совместимого Portal можно явно задать
  `CHATBALLS_OPERATOR_OAUTH=true` в deployment environment для
  `backend-app` и пересоздать только этот сервис. Публичный обратный прокси
  должен принимать HTTPS/WSS, сам формировать доверенный `X-Forwarded-Proto`,
  сохранять Host/SNI, корректно передавать WebSocket upgrade и Authorization
  для server-to-server WSS. Backend-порты не должны быть доступны клиентам
  в обход доверенного ingress. Отключите запись query OAuth/callback,
  Authorization/Cookie, тел запросов и ответов в логах ingress, APM и трассировке.
  Подтвердите проверку, не сохраняя значение секрета или необработанные логи.
- Войдите в Operator App повторно, с TOTP по текущей политике, чтобы
  зафиксировать актуальное доказательство входа. У администратора организации:
  **Настройки → Внешние приложения**, создайте confidential app с точным
  HTTPS callback, указанным совместимым DKD, без query и fragment. Для
  пилота задайте только `conversations:read`, `conversations:realtime` и,
  если включён Guest Identity, `contacts:reference`. **Не** выдавайте
  `messages:send` для режима чтения. Секрет показывается однократно;
  перенесите его напрямую в закрытый серверный ввод DKD, не в переписку.
  Разрешение оператора должно принадлежать его текущей персональной
  сессии, организации и membership; не входить за него общей учётной записью.
- Подтвердите HTTPS и WSS на двух тестовых ролях и запрет чужой организации.
  Contact Reference выдаёт ссылку на контакт из доступного диалога, но старый
  номер в карточке не считается доказательством владения. Не проверяйте это
  отправкой сообщений гостям.

## Остановка и откат

Сначала отключите OAuth в конфигурации приложения и пересоздайте
`backend-app` с тем же манифестом; это рубильник доступа, не откат схемы.
При необходимости отключите регистрацию внешнего приложения штатным UI.
Владелец выбрал полное восстановление предыдущей версии приложения,
конфигурации и PostgreSQL из проверенного резервного комплекта. Совместимость
старых бинарников с обновлённой схемой не является условием пилота.
Обратных миграций, новых механизмов rollback или отдельного стека нет.
Перед восстановлением остановите запись и отдельно проверьте, какие данные
появились после точки backup, чтобы не потерять их незаметно.

Проверки и ограничения описаны в [Handoff](operator-oauth.md). Теги, публикация
релиза, миграция и запуск на production в рамках этой работы не выполняются.

### OAuth logging: canonical frontend

The canonical frontend Nginx writes method, normalized path, status, bytes,
and a request ID, without raw requests, query, referrer, headers or body. The
OAuth API locations suppress Nginx upstream-error lines, which otherwise embed
the raw request; the 4xx/5xx outcome remains in the access log. Build a fresh
frontend image from the reviewed RC and validate it **before** retiring a local
log override. This does not change transporter, Native Mirror, API Connector,
OAuth client registrations, tokens, or the database.

The bundled Caddyfile does not enable HTTP access logging; per-site imports
and the external ingress are installation-specific. Keep outer Traefik/Nginx
or Caddy access logs query-free and redact headers; never turn on debug tracing
or capture bodies for OAuth. Gunicorn's canonical Compose commands do not
enable access logging. Do not add `--access-logfile`/debug at runtime without
checking the actual worker log. Django operates with OAuthLib logging disabled
and production DEBUG off; do not capture request headers, query, body or
locals in a third-party error handler. Validate all active layers on the
target release with unique synthetic markers (including returned errors);
checking Nginx alone is not proof for the production chain.

The Nginx regression uses a local synthetic upstream returning 400, followed by
an unavailable upstream returning 502, with distinct synthetic credential
markers. It asserts retained method/path/status/request ID and absence of
all markers from the test access and error logs.

### Reauthentication in operator consent

The Chatballs SPA reuses native sign-in and TOTP on the consent route, then
reloads the original request and shows the verified operator identity. The
backend verifies the existing enabled client and exact redirect before
returning the reauthentication prompt. A live personal session goes straight
to explicit consent regardless of the last login time. A password-only native
session predating the feature does not need an OAuth marker. For a TOTP account,
the current secret must have been verified in that exact session; without that
proof, or after expiry, revocation or a relevant security change, use native
sign-in again. Trusted organization provisioning retains its separate recent
login requirement. Consent, authorization code, token and employee approval
lifetimes are unchanged. The Portal can replace a recent expired state with a
new one; it cannot exchange the expired transaction's code. This policy update
requires backend-app only and has no migrations or new configuration.
