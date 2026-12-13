# Ограниченный поиск SECID MOEX ISS

`MoexIssSourceProfile.reference_endpoint` строит кандидатный endpoint для
ограниченного получения блока `securities` без указания конкретного SECID.
Параметр `limit` обязателен в пределах 1–1000 и не является гарантией
полноты списка: актуальные правила пагинации и фильтры MOEX должны быть
проверены отдельно.

`MoexIssReferenceService`:

- принимает только исходные `bytes` от внедряемого fetcher-а;
- проверяет компактный или extended блок `securities` и обязательный `SECID`;
- сохраняет исходные байты в результате;
- отклоняет пустые, неканоничные и превышающие лимит SECID;
- не назначает валюту, купон, активность, торговую доску или инвестиционный
  смысл.

## Ручной live-пробник

Команда требует тех же подтверждений источника, TLS, ограничений размера,
таймаутов и повторов, что и history/current режимы:

```bash
PYTHONPATH=src \
MOEX_ISS_LIVE_CONFIRM=I_UNDERSTAND_MOEX_LIVE_REQUESTS \
MOEX_ISS_PERMISSION_EVIDENCE='<non-secret approved terms/ticket reference>' \
python -m bond_intelligence.interfaces.moex_iss_live \
  --confirm-live \
  --mode reference \
  --market bonds \
  --board TQOB \
  --reference-limit 100
```

Пробник печатает число строк, список колонок, первые десять SECID и
размер ответа. В режиме reference для рынка облигаций флаг
`--save-reference` сохраняет исходные байты локально в исключённом
из Git каталоге `data/bronze`. Пробник печатает путь и время получения.
Порядок импорта описан в [руководстве по справочнику](BOND_MARKET_CATALOG.md).
Полученный SECID нужно дополнительно проверить через current и
history запросы; наличие в списке `securities` само по себе не подтверждает
торговую активность, права использования данных или корректность финансовых
семантик.

Публичные тесты используют синтетические ответы и не обращаются к MOEX.
