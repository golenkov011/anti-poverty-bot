# G432 — privacy revoke/account close и доступ к платёжным админским данным

Дата: 2026-12-29  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый commit: `d2915a3cdace1d2f002088062bfb7c2621f0b562`  
Статус: документационный аудит; owner decision и legal retention policy не утверждены этим документом.

## 1. Цель

Уточнить, как должен вести себя будущий read-only `/payment_case CHARGE_ID`, если владелец платежа отозвал privacy consent или начал/завершил account close. Отдельно проверить, не создаст ли новый запрет ложное ощущение безопасности, если существующие админские команды продолжают показывать те же платёжные данные.

Это инженерный анализ текущих контрактов, а не юридическое заключение о допустимом основании обработки или сроках хранения.

## 2. Подтверждённые факты текущего кода и документов

### 2.1 Privacy revoke

A3 lifecycle contract и SQLite capability показывают:
- `/revoke_privacy` атомарно переводит Authorization Fence в `PRIVACY_REVOKE` и блокирует новые dispatch;
- прикладные финансовые, диагностические, reminder и AI product rows удаляются в той же транзакции;
- payment ledger, subscriptions, ExternalOperation и Telegram payment evidence остаются;
- сама команда не отменяет подписку;
- повторное согласие возможно только отдельным явным действием пользователя; обычная кнопка не восстанавливает аккаунт в `ACCOUNT_CLOSE`.

Техническое сохранение платёжных строк не доказывает само по себе, что любой администраторский просмотр этих строк допустим или необходим.

### 2.2 Account close

Двухфазный A3 flow:
- сначала фиксирует `ACCOUNT_CLOSE`, блокирует dispatch и удаляет privacy acceptance;
- сохраняет данные до подтверждения точной отмены автопродления у Telegram;
- при UNKNOWN/IN_PROGRESS/NEEDS_REVIEW или ошибке хранения оставляет данные и fence заблокированными;
- после точного cancellation receipt удаляет продуктовые данные, переводит subscription в cancelled;
- payment ledger и ExternalOperation сохраняются.

Следовательно, состояние `ACCOUNT_CLOSE` может означать как «закрытие начато, финализация ещё не доказана», так и «продуктовые данные уже удалены». Нельзя определять стадию только по одному blocked-флагу.

### 2.3 Retention и юридическая неопределённость

G176 фиксирует, что retained payment/event/review/chain таблицы содержат прямые user IDs и provider identifiers, а source code не задаёт для них retention срок. В G292 O292-11/O292-14 предложено:
- отделить обязательные payment/accounting evidence от профиля и финансовых ответов;
- определить для каждой категории цель, основание, минимальный набор, срок/trigger удаления, доступ и audit;
- legal hold допускать только по конкретному основанию, ограниченному объёму, сроку пересмотра и access control;
- не считать indefinite retention утверждённым решением.

Эти документы не дают оснований самостоятельно назначить срок хранения или объявить просмотр после отзыва согласия законным/незаконным.

## 3. Существенный риск: единичный gate на /payment_case недостаточен

В текущем коде существуют отдельные admin read surfaces, в частности:
- `/payment_review`;
- `/payment_events`;
- `/payment_recovery_pending`;
- `/subscription_chains`;
- другие payment reconciliation/recovery команды.

G176 ранее зафиксировал, что операторские команды могут показывать user IDs, transaction references, суммы, тарифы, expiry и operator metadata. Некоторые команды выполняют не только чтение, но и подготовку/подтверждение восстановления.

Поэтому если будущий `/payment_case` будет запрещён после revoke/close, а старые команды продолжат показывать тот же charge/user/event/chain, получится обход ограничения через соседний интерфейс. Это не закрывает задачу приватности.

Перед изменением доступа нужен единый inventory всех admin read surfaces и раздельная классификация:
1. очередь/обзор без персональных полей;
2. точная платёжная сверка по одному charge ID;
3. recovery/refund/cancellation mutation;
4. служебные технические сведения и audit evidence.

Не следует автоматически отключать все payment operations: часть из них нужна для безопасного учёта уже подтверждённых платежей, возврата или завершения account close. Но read access и write/compensation capability должны иметь отдельные правила.

## 4. Временная консервативная матрица для будущего dossier

Это предложение для обсуждения, не принятое продуктовое или юридическое решение.

| Состояние | Что известно из системы | Временное поведение `/payment_case` |
|---|---|---|
| Fence отсутствует, повреждён или owner неоднозначен | Нельзя доказать корректное состояние доступа | `UNAVAILABLE` / `CONFLICT`; ничего не раскрывать |
| Fence разрешён, текущая privacy acceptance действительна | Нет lifecycle-блокировки; обычная проверка admin ID обязательна | Разрешать только точный dossier в минимальном объёме, если это будет отдельно одобрено |
| `PRIVACY_REVOKE` | Продуктовые данные удалены, платёжные evidence остаются | Временно не показывать dossier до утверждения purpose/access/retention policy |
| `ACCOUNT_CLOSE` | Закрытие может быть незавершённым либо финализированным; dispatch заблокирован | Временно не показывать dossier через обычный admin read path; отдельный recovery/close workflow должен использовать только свои purpose-bound capabilities |
| Fence state неизвестен либо запрос к БД не завершён | Нет надёжного результата | Fail closed; не маскировать как NOT_FOUND |

Важно: `dispatch_blocked` само по себе не является универсальным законом запрета чтения. Временное ограничение выше — защитное решение для ещё не утверждённого dossier API, а не переопределение семантики Authorization Fence для всей системы.

## 5. Рекомендуемое архитектурное решение

До юридической и owner-фиксации не реализовывать dossier read access для `PRIVACY_REVOKE` и `ACCOUNT_CLOSE`. Одновременно не считать, что это уже защищает данные: сначала нужно составить единый inventory текущих команд и определить, какие из них уже показывают retained payment evidence после lifecycle transitions.

После решения:
- один централизованный policy function для админского payment read;
- точный admin identity check в handler остаётся обязательным;
- purpose-bound capability для dossier, без повторного использования write UoW;
- отдельный доступ recovery/refund/cancellation workflow, основанный на минимальных полях и точной операции;
- audit каждого чувствительного dossier-read: actor, target charge, purpose/reason, timestamp, outcome; не писать payload, HMAC, секреты и финансовый профиль;
- не добавлять второй payment journal и не дублировать данные;
- сроки и legal hold задаются только отдельной утверждённой retention matrix после qualified legal review.

## 6. Что не разрешено этим аудитом

Документ не разрешает:
- менять доступ существующих админских команд;
- добавлять `/payment_case` или read capability;
- менять Authorization Fence semantics;
- добавлять audit tables, retention jobs или DDL;
- удалять/анонимизировать payment evidence;
- менять refund/recovery/cancellation поведение;
- обращаться к Neon/production DB или Telegram;
- запускать тесты/CI, merge, deploy или переключать backend.

## 7. Следующий безопасный этап

G433 — полный source inventory админских payment read surfaces: точные команды, handler auth, данные в ответе, вызываемые storage/service функции, наличие fence-first, возможные раскрытия после `PRIVACY_REVOKE` и `ACCOUNT_CLOSE`. Результат должен разделить уже существующие поверхности и будущий `/payment_case`, чтобы не создать ложную гарантию защиты одним новым endpoint.

Тесты и runtime-проверки не выполнялись. Production/Neon, Telegram, backup и внешние provider logs не проверялись.
