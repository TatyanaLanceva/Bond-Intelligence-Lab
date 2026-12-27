# Cloud-02: выбор площадки — исследование 2026-12-27

Это предварительный отбор, не разрешение на развёртывание. Целевой бюджет
остаётся нулевым; доступность аккаунта, региона, права на данные и
фактические расходы не подтверждены.

| Площадка | Оценка |
| --- | --- |
| Oracle OCI Always Free | Приоритетный кандидат для существующего Python/SQLite. По текущим условиям A1: 2 OCPU и 12 GB суммарно, 200 GB блочного хранения включая boot volume. Риск отсутствия свободной мощности и отзыва простаивающих VM. Не переходить на Pay As You Go. |
| Google Compute Engine Free Tier | Одна e2-micro в допустимых регионах США, 30 GB-month стандартного диска. Платёжный аккаунт и ограничение бесплатной квоты. Spend caps не являются гарантией нулевых расходов на постоянные ресурсы; без подтверждённого ограничения не принимать. |
| Cloudflare Workers / Durable Objects | Возможный отдельный координатор, не прямой перенос Python/SQLite: другой API хранения, ограничения выполнения, потребуется отдельная адаптация. Free: SQLite-backed objects, 1 GB на объект и 5 GB суммарно. |
| Render Free | Не подходит для хранения состояния на локальном диске: файлы теряются при остановке/рестарте, бесплатная БД ограничена по сроку. |
| GitHub Actions | Только разработка и автономные тесты, не production-сбор. |

## Источники

- Oracle Always Free: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- Oracle Free Tier: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm
- Google Free Tier: https://docs.cloud.google.com/free/docs/free-cloud-features
- Google Spend Caps: https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps
- Google limitations: https://docs.cloud.google.com/billing/docs/how-to/budget-api-spend-cap
- Cloudflare: https://developers.cloudflare.com/durable-objects/platform/limits/
- Render: https://render.com/docs/free
- MOEX ISS: https://www.moex.com/a8531
- Условия использования: https://www.moex.com/ru/uchastnikam-torgov/informatsionnye-servisy

Перед запуском необходимо отдельно подтвердить применимые условия MOEX
для автоматического получения данных с выбранного хоста, сохранения и
передачи на закрытое хранилище. Бесплатный доступ с задержкой сам по себе
не подтверждает право на все способы последующего использования.
Не публиковать реальные архивы, ключи или персональные сведения.

## Критерии приёмки

Проверить законную доступность регистрации, нулевой тариф без платного
апгрейда, квоты диска и трафика, доступность Python 3.11, региональные
ограничения источника, TLS, мониторинг, резервное копирование, порядок
восстановления и отсутствие параллельного локального сборщика.
Утвердить площадку отдельно. Никакие ресурсы в ходе исследования
не создавались.
