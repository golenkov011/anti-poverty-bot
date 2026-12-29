# G437 — feasibility of hybrid Telegram evidence in payment recovery

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый HEAD: `a7f7054ded5259124b2fda560cdf90cf666f514c`  
Режим: read-only source audit; implementation/DDL/DB не выполнялись.

## 1. Главный вывод

Утверждённая hybrid policy логически совместима с существующим Telegram subscription-update flow, но **сейчас recovery не может безопасно получить нужное provider evidence через готовые capability методы**.

Это не причина добавлять новую таблицу. Достаточно спроектировать минимальный read path к уже существующему `telegram_subscription_update_inbox`, но сначала нужно строго определить, какие статусы receipt могут служить evidence и как связывать receipt с recovery candidate.

## 2. Что уже хранится

T1 в `SQLiteSubscriptionUpdateInboxCapability.record_update()` сохраняет:
- bot identity;
- Telegram update ID;
- user ID;
- HMAC digest invoice payload;
- digest algorithm/key version;
- provider state: `active`, `canceled` или `failed`;
- received_at;
- status `received`.

T2 после fence-first + payment-scope lock:
- проверяет точный user и receipt identity;
- сопоставляет HMAC digest с invoice payload конкретной chain;
- требует exact paid payment + active subscription + chain;
- для успешно применённого receipt записывает `chain_initial_charge_id`, sequence epoch и `processed`;
- `canceled` отключает auto-renew;
- `active` включает auto-renew только при разрешённом Fence и chain state `active`;
- при blocked Fence `active` остаётся `needs_review`, а `canceled` разрешён только как узкая операция отключения.

T1 не хранит исходный invoice payload в inbox. Сравнение возможно только через HMAC keyring и exact payload, полученный из проверенного recovery candidate/chain.

## 3. Недостающий read path

Существующие методы:
- `get_update_receipt(bot_identity, update_id)` — требует заранее известный update ID;
- `get_update_receipt(bot_identity, update_id, user_id)` — требует известный update ID и user;
- `list_pending_updates(user_id)` — возвращает только `status='received'`.

В просмотренном capability нет метода для чтения уже processed receipts по user/chain или поиска receipt по payload digest. Recovery не знает update ID, поэтому текущих методов недостаточно.

Минимальное направление без новой таблицы:
- добавить purpose-bound read в уже существующую subscription-update capability;
- ограничить выборку точными bot identity + user ID;
- возвращать только необходимые поля receipt, без raw invoice payload;
- сопоставлять payload digest в памяти с HMAC, рассчитанным от точного recovery candidate payload;
- для renewal дополнительно проверять exact `chain_initial_charge_id`;
- не читать inbox через общий `get_db()` из другого DB context и не обходить UoW.

Не следует делать общий административный list API для всех receipt.

## 4. Разница first-payment и renewal

### First-payment recovery

До recovery chain/subscription может отсутствовать. Поэтому T2 не мог завершить обычное применение update: его contract требует exact paid payment + active subscription + chain.

Возможные данные:
- T1 receipt уже есть со статусом `received`;
- receipt может быть `needs_review` после предыдущего mismatch/conflict;
- exact processed receipt обычно отсутствует именно потому, что interrupted activation не создала необходимые локальные записи.

Следствие: нельзя требовать processed receipt как единственный допустимый источник для first-payment recovery. Для pending T1 receipt потребуется отдельная проверка:
1. bot identity и user точные;
2. digest algorithm/key version поддерживаются;
3. HMAC digest точно совпадает с payload из recovery candidate;
4. нет identity conflict;
5. provider state — только `active` или `canceled`; `failed` не доказывает текущее auto-renew;
6. receipt не был ранее применён к другой chain;
7. финальная запись/применение проходит в той же fenced recovery transaction.

Если receipt отсутствует или не проходит exact match, применяется утверждённая operator-attestation fallback. Если receipt конфликтует или неоднозначен, это не «отсутствие receipt»: recovery должен остановиться на manual review, не переключаться автоматически на ручной fallback.

### Renewal recovery

У renewal обычно уже есть первоначальная chain и active subscription. Поэтому receipt может быть уже T2-processed и иметь exact `chain_initial_charge_id`.

Provider evidence считается кандидатом только если:
- bot identity и user точные;
- `chain_initial_charge_id` равен exact initial charge этой chain;
- payload digest совпадает с HMAC exact chain invoice payload;
- receipt status/state/sequence допускают однозначный вывод;
- нет конфликтующего receipt.

Pending T1 receipt можно применить только через существующий T2 contract или узкое расширение того же UoW; нельзя вручную обновлять `auto_renew` в обход T2.

## 5. Семантика статусов evidence

- `processed + active`: provider подтверждение enabled, только если receipt привязан к exact chain и не устарел по T2 sequence semantics.
- `processed + canceled`: provider подтверждение disabled, только при exact chain binding.
- `received + active/canceled`: T1 receipt ещё не применён; может стать evidence только после exact user/bot/payload validation и атомарного chain binding внутри recovery UoW. Не считать его заранее применённым T2 receipt.
- `needs_review`: не использовать как положительное evidence; конфликт/неоднозначность требует manual review.
- `processed + failed`: не является доказательством enabled или disabled; failed renewal state не меняет auto-renew в текущем T2.
- отсутствие receipt: разрешает operator attestation fallback по утверждённой hybrid policy.
- несколько несовместимых exact receipts: manual review; не выбирать случайный или наиболее удобный.

Ordering для нескольких receipts должен повторять существующую T2 sequence/epoch семантику. Нельзя изобретать второй алгоритм определения «последнего» события.

## 6. Fence и приоритет источников

Приоритет источников не отменяет Authorization Fence:
1. сначала lock Fence;
2. blocked `PRIVACY_REVOKE` или `ACCOUNT_CLOSE` — никакого enable/recovery entitlement независимо от provider receipt или admin attestation;
3. только при разрешённом Fence читать payment scope и exact receipts;
4. provider evidence имеет приоритет над ручным значением;
5. ручная attestation допустима только если подходящего receipt действительно нет;
6. конфликтующий/неоднозначный receipt блокирует автоматический fallback.

При blocked Fence разрешённое lifecycle действие по обработке точного `canceled` receipt остаётся в рамках уже существующего T2 contract и не даёт права на entitlement recovery.

## 7. Новые тесты к G434/G436

Добавить к существующей матрице, не создавая отдельный тестовый framework:

1. Exact processed `active` receipt + same bot/user/chain/payload overrides conflicting operator `disabled`.
2. Exact processed `canceled` receipt overrides operator `enabled`; auto-renew remains disabled.
3. Wrong user, bot identity, chain or payload digest is never accepted as provider evidence.
4. T1 pending receipt exact-matches first-payment recovery candidate; it is bound/applied atomically or recovery stays manual review — no partial auto-renew mutation.
5. T1 pending receipt with unsupported HMAC key version fails closed.
6. `needs_review` / conflicting receipt blocks operator fallback and leaves recovery unresolved.
7. `failed` receipt does not decide auto-renew state.
8. No receipt permits explicit operator attestation only through existing two-step admin workflow.
9. Blocked Fence blocks `active` receipt and operator `enabled` alike.
10. A receipt bound to one chain cannot be reused for another chain.
11. Two competing receipts with ambiguous ordering lead to manual review.
12. Receipt application and recovery mutations rollback together on injected DB failure.

## 8. Implementation boundary

Recommended smallest design:
- reuse `telegram_subscription_update_inbox` and existing HMAC keyring;
- add only the narrow query required to fetch candidate receipts for one bot + one user (and exact chain when available);
- share T2's exact digest/identity/sequence validation instead of writing a second validator;
- use one recovery UoW and existing lock order Fence -> payment scope -> confirmation/evidence;
- do not create new tables, general-purpose evidence framework, new consent capability or raw payload storage;
- do not bypass T2 for pending receipts;
- keep PostgreSQL fail-closed until an equivalent fence-aware adapter and integration tests exist.

This document does not authorize implementation, DDL, migrations, database/Neon access, Telegram calls, CI dispatch, merge or deployment.

## 9. Verification

Reviewed:
- `subscription_update_service.py`;
- `sqlite_payment_capabilities.py` (T1 inbox and T2 application capabilities);
- `tests/test_subscription_update_service.py`;
- `commercial_storage.py` recovery flow;
- G434, G435 and approved G436 policy.

No tests executed; no code or database changes.
