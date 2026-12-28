# G330 — уточнение post-revoke / post-delete recovery: first payment vs renewal

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Основа: исходники текущей ветки после G329.

## Зачем нужен этот документ

Уточнить формулировку G328. Утверждение, что оба recovery-пути одинаково могут вернуть доступ после account delete, было слишком широким. Статический разбор точных предикатов показывает разные результаты для первого платежа и renewal.

## Подтверждённое поведение

### 1. Privacy revoke без account delete

`revoke_privacy_consent(user_id)` удаляет `payment_recovery_confirmations`, но сохраняет подписку и платёжные evidence/ledger. Статус подписки не переводится в cancelled.

First-payment recovery:
- `prepare_payment_recovery_confirmation` допускает текущую подписку со статусом active, если charge ID и expiry совпадают с проверяемым первым платежом;
- если у текущей подписки `auto_renew=0`, но срок ещё не истёк, условие всё равно допускает эту же подписку;
- вторая команда принимает операторское значение `enabled|disabled`;
- `recover_confirmed_first_payment` затем записывает это значение в subscription и chain, в том числе может установить `auto_renew=1`.

Следовательно, после privacy revoke, пока подписка остаётся active и платёжное доказательство подходит, администратор может повторно подготовить recovery и включить auto-renew без нового privacy consent и без отдельного подтверждения пользователя. Это не обязательно восстанавливает уже имеющийся доступ (он мог сохраниться), но способно изменить критичный платёжный параметр после отзыва согласия.

Renewal recovery:
- `_renewal_recovery_state` требует существующую подписку со статусом active, совпадающий тариф и корректные initial/latest paid payment/chain;
- поэтому после обычного privacy revoke, когда subscription остаётся active, renewal recovery потенциально остаётся допустимым;
- подтверждение renewal также записывает операторский выбор auto-renew в subscription и chain.

Оба пути используют только `payment_user_locks`, не проверяют Authorization Fence и не проверяют действующий privacy consent. Поэтому post-revoke риск для renewal — не выдача новой подписки с нуля, а продление существующей и изменение auto-renew.

### 2. Account delete

`delete_account_data(user_id)` удаляет `payment_recovery_confirmations`, сохраняет платёжные доказательства и переводит текущую подписку в `status='cancelled', auto_renew=0`.

First-payment recovery:
- подготовка не требует, чтобы существующая подписка была active;
- в `recover_confirmed_first_payment` subscription UPSERT делает `status='active'` и заменяет plan, dates, charge ID и auto-renew;
- отдельного tombstone/account-close/fence check в этой функции нет.

Следовательно, подтверждённый source-level риск: после account delete сохранённые доказательства первого recurring-платежа могут позволить администратору повторно активировать отменённую подписку.

Renewal recovery:
- `_renewal_recovery_state` явно требует `current.status == 'active'`;
- после account delete статус cancelled, поэтому renewal recovery не проходит этот предикат, пока другая операция не активирует подписку.

Следовательно, G328 нужно исправить: renewal recovery сам по себе не восстанавливает entitlement после штатного account delete. Он всё ещё не fenced и остаётся уязвимым к гонкам и post-revoke сценариям, но это отдельный риск.

## Матрица

| Сценарий | First-payment recovery | Renewal recovery |
|---|---|---|
| Privacy revoke, подписка active | Допускается при совпадающем charge/expiry; может переписать auto-renew | Допускается при точной активной chain; может продлить и переписать auto-renew |
| Account delete, подписка cancelled | Может UPSERT-ом вернуть status=active | Отсекается предикатом current.status == active |
| Authorization Fence blocked | Не проверяется | Не проверяется |
| Новый explicit consent пользователя | Не проверяется | Не проверяется |

## Важные ограничения вывода

- Это статический анализ исходников ветки, не production DB.
- Не проверено, есть ли подходящие неразрешённые payment events/review rows в production.
- Для account delete вывод о first-payment recovery условен наличием сохранённого валидного доказательства и прохождением всех остальных точных recovery-предикатов.
- Операторская двухшаговая команда требует admin confirmation, но это не заменяет пользовательское согласие на повторное включение автопродления.
- Не делается вывод, что любое восстановление после privacy revoke должно быть запрещено: нужен отдельный продуктовый/legal policy.

## Решения, которые нужны до исправления

1. **После privacy revoke:** разрешено ли продлевать/восстанавливать entitlement из сохранённого Telegram payment evidence? Независимо от этого, разрешено ли менять auto-renew без нового пользовательского подтверждения? Безопасная базовая позиция — не включать auto-renew по одному лишь административному флагу, если нет проверяемого пользовательского основания.
2. **После account delete:** считать ли account-close tombstone окончательным запретом на восстановление доступа для того же Telegram user ID, даже если исходный платёж был реальным? Технически это требует durable close marker/fence, который не удаляется вместе с пользовательскими данными.
3. **При повторной регистрации:** если пользователь явно создаёт новый аккаунт/снова принимает privacy notice, разрешать ли связывать старый Telegram payment evidence с новой пользовательской сессией? Это отдельная процедура reauthorization, а не автоматическое recovery.

## Рекомендуемая реализация после policy decision

- Recovery должен открывать общий fenced payment UoW и lock fence до чтения recovery confirmation и платёжных доказательств.
- Fence должен проверяться в той же транзакции, что и изменение subscription/chain/review/inbox.
- Account-close tombstone не должен удаляться процедурой очистки.
- Автопродление должно включаться только при наличии доказуемого пользовательского разрешения, не просто по выбору администратора.
- Renewal и first-payment recovery должны иметь разные policy gates: первый может создавать entitlement, второй только изменяет уже активную подписку.
- Добавить конкурентные тесты: revoke/delete между prepare и confirm; revoke/delete после claim, но до user lock; tombstone сохраняется; auto-renew не включается без пользовательского proof; renewal отказывается после account close.
- Не смешивать это с миграцией SQLite/PostgreSQL или Generation Core backfill.

## Что не менялось

Python-код, тесты, схема, DDL, миграции, DB, Neon, Infrlo, Telegram API, production, CI и deployment не менялись. Тесты не запускались. Ветка не сливалась в `main`.
