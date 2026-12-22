# Архитектура EXPIM

## 1. Система (прототип)

Модульный монолит: один процесс FastAPI отдаёт и REST API, и статический интерфейс.

```mermaid
flowchart LR
    U[Руководитель] --> UI[HTML / CSS / JavaScript]
    UI -->|REST, JSON| API["main.py: маршруты и валидация"]
    API --> OPS["operations.py: запись операций"]
    API --> REP["reporting.py: отчёт за период"]
    API -->|справочники и транзакция отчёта| DAO
    OPS --> FIFO["fifo.py: чистая бизнес-логика"]
    REP --> FIFO
    OPS --> DAO["database.py: схема и транзакции"]
    REP --> DAO
    REP --> SQL["sql/reporting.sql"]
    DAO --> DB[(SQLite)]
    SQL --> DB
```

## 2. Схема прототипа (фактически реализована)

```mermaid
erDiagram
    products ||--o{ marketplace_products : "имеет идентификаторы"
    marketplaces ||--o{ marketplace_products : "содержит"
    products ||--o{ purchase_batches : "поступает партиями"
    marketplace_products ||--o{ sales : "продаётся"
    sales ||--o{ sale_expenses : "несёт расходы"

    products {
        int id PK
        text name UK
    }
    marketplaces {
        int id PK
        text code UK
        text name
    }
    marketplace_products {
        int marketplace_id PK, FK
        int product_id PK, FK
        text external_sku
    }
    purchase_batches {
        int id PK
        text purchase_date
        int product_id FK
        int quantity
        int unit_cost_kopecks
    }
    sales {
        int id PK
        text sale_date
        int marketplace_id FK
        int product_id FK
        int quantity
        int unit_price_kopecks
    }
    sale_expenses {
        int sale_id PK, FK
        text expense_type PK
        int amount_kopecks
    }
```

Служебная таблица `app_meta` отмечает, что пример данных уже загружен.

Связи:

- Товар связан с маркетплейсом через `marketplace_products` (внутренний товар ↔ артикул площадки). Значения артикулов в прототипе условные.
- Продажа ссылается на пару (маркетплейс, товар) составным внешним ключом.
- Расходы продажи хранятся строками по типам; в отчёте они сворачиваются до одной строки на продажу перед соединением, поэтому суммы не размножаются.
- Распределение FIFO не хранится: оно вычисляется при каждом запросе.

## 3. Обоснование решений

| Решение | Причина |
|---|---|
| Деньги в целых копейках, ввод через `Decimal` | Нет ошибок двоичной арифметики |
| FIFO как чистая функция | Тестируется отдельно, один код для проверки и отчётов |
| Динамический расчёт FIFO | Операции задним числом не требуют пересчёта сохранённых данных |
| `BEGIN IMMEDIATE` при записи | Проверка остатков и вставка атомарны; параллельные записи не уведут остаток в минус |
| SQLite, без сборки фронтенда | Локальный запуск одной командой |

Порядок операций: по дате; в один день поступления раньше продаж; внутри типа по `id`. Склад общий для всех маркетплейсов.

## 4. Предлагаемая производственная схема (не реализована)

```mermaid
erDiagram
    products ||--o{ marketplace_products : maps
    marketplace_accounts ||--o{ marketplace_products : lists
    suppliers ||--o{ purchase_orders : receives
    purchase_orders ||--o{ goods_receipts : fulfilled_by
    goods_receipts ||--o{ inventory_batches : creates
    products ||--o{ inventory_batches : stocked_as
    warehouses ||--o{ inventory_batches : holds
    marketplace_products ||--o{ sales : sold_as
    sales ||--o{ returns : reversed_by
    sales ||--o{ fifo_allocations : consumes
    inventory_batches ||--o{ fifo_allocations : supplies
    marketplace_accounts ||--o{ financial_operations : reports
    sales |o--o{ financial_operations : attributed_to
    marketplace_accounts ||--o{ sync_runs : synchronized_by
    sync_runs ||--o{ raw_documents : stores
    raw_documents ||--o{ operation_revisions : produces
```

Отличия от прототипа:

- `fifo_allocations` сохраняются с версией расчёта; закрытые периоды фиксируются.
- `returns` ссылаются на исходную продажу и возвращают товар по её партиям (правило нужно согласовать с бухгалтерией).
- `financial_operations` объединяют комиссии, логистику, рекламу, хранение, штрафы, компенсации и общие расходы; часть не привязана к продаже.
- `operation_revisions` хранят историю изменений вместо перезаписи.
- СУБД: PostgreSQL, миграции, резервное копирование, аутентификация и аудит.

## 5. Стратегия интеграции с API маркетплейсов (предложение)

Конкретные методы Ozon Seller API и Wildberries API, лимиты и форматы нужно проверить по актуальной документации перед разработкой.

1. Отдельный адаптер на площадку преобразует ответы в общий внутренний формат.
2. Исходные ответы сохраняются без изменений — для сверки и повторной обработки.
3. Инкрементальная загрузка по расписанию с перекрывающимся окном в несколько недель.
4. Идемпотентность по ключу (аккаунт, тип операции, внешний ID операции и ID позиции, если он есть); точный состав ключа зависит от гарантий уникальности идентификаторов операций и позиций в API источника.
5. Соблюдение лимитов: очередь, повторы с экспоненциальной задержкой, журнал синхронизаций.
6. **Корректировки задним числом:** изменённая запись создаёт новую ревизию, затем FIFO пересчитывается с самой ранней затронутой даты; изменения в закрытых периодах оформляются корректировками текущего периода.
7. Токены хранятся в защищённом хранилище, не в коде и не в базе в открытом виде.
8. Несопоставленные артикулы попадают в очередь ручного сопоставления.

## 6. Подключение новых модулей

Все модули используют общие справочник товаров, партии, продажи и финансовые операции:

- **Закупки и приёмка** — создают партии, которые уже потребляет FIFO.
- **Склад** — остатки и движения по тем же партиям; перемещения, инвентаризации, списания.
- **Автоматизация** (точка заказа, оповещения) — читает продажи и остатки через слой отчётов.
- **ИИ-ассистенты** — получают данные через API только на чтение; расчёты выполняет детерминированный код, а не модель; изменения данных требуют подтверждения человека.
