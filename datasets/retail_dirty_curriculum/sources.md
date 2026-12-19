# Sources — Multi-Retail Dirty Sales Cleaning Curriculum

**Build date (Asia/Tokyo):** 2026-09-21 
**Package license:** CC0-1.0 (original synthetic curriculum by kaitoland) 
**Data nature:** **100% SYNTHETIC** teaching pack. Dirty rows, clean ground truth, dirt event log, and metrics are all generated (`is_synthetic=true`, `generation_seed=20260921`).

## What this is

A **multi-channel data-cleaning curriculum** with intentional, labeled dirt:

| Channel | Dirty file | Clean ground truth | Grain |
| --- | --- | --- | --- |
| Cafe POS | `dirty_cafe_pos.csv` (8,000) | `clean_cafe_pos.csv` | `transaction_id` (`CPOS_*`) |
| Retail store | `dirty_retail_store.csv` (10,000) | `clean_retail_store.csv` | `transaction_id` (`RSTORE_*`) |
| Excel-export style | `dirty_excel_export.csv` (3,511 incl. junk rows) | `clean_excel_export.csv` (3,500) | `row_id` (`XLS_*`) |

Teaching layer:

- `dirt_taxonomy.csv` — 20 documented dirt codes (D01–D20) with quality dimensions 
- `dirt_event_log.csv` — row/column-level log of every injected dirt event (~17k) 
- `before_after_metrics.csv` — completeness / uniqueness / event-rate scorecard 
- `lesson_index.csv` — L01–L08 progressive cleaning lessons 
- `schema_inspiration_map.csv` — honesty map to evidence hosts (themes only) 
- `data_dictionary.csv`

## What this is NOT

- **Not** a redistribution of `ahmedmohamed2003/cafe-sales-dirty-data-for-cleaning-training` or `…/retail-store-sales-dirty-for-data-cleaning` (both **CC-BY-SA-4.0**). 
- **Not** a redistribution of `shivavashishtha/dirty-excel-data` (**unknown** license). 
- **Not** a thin clone: schemas, catalogs, IDs (`CPOS_` / `RSTORE_` / `XLS_`), and the dirt taxonomy are original. 
- **Not** real POS / ERP extracts.

## Inspiration hosts (theme / curriculum only — not data sources)

Inspected via Kaggle API on 2026-09-21:

| Kaggle ref | License | Nature | Why not redistributed |
| --- | --- | --- | --- |
| `ahmedmohamed2003/cafe-sales-dirty-data-for-cleaning-training` | CC-BY-SA-4.0 | Synthetic dirty cafe (~10k) | ShareAlike would force SA on the pack; a lightly edited clone would add little |
| `ahmedmohamed2003/retail-store-sales-dirty-for-data-cleaning` | CC-BY-SA-4.0 | Synthetic dirty retail (~12.5k) | Same SA + thin-clone risk |
| `shivavashishtha/dirty-excel-data` | unknown | Dirty Excel practice file | Muddy license — excluded entirely |

Learners who want those hosts should download them from the authors’ pages; this pack points, it does not rehost.

## Generation method (high level)

1. Build clean synthetic transactions from original menus/catalogs (seed `20260921`). 
2. Inject dirt by code (D01–D20) at documented rates; append every injection to `dirt_event_log.csv`. 
3. Ship dirty + clean pairs so learners can score their pipelines against ground truth. 
4. Pre-compute `before_after_metrics.csv` for lesson L08 scorecards.

## Citation

`kaitoland/retail-dirty-cleaning-curriculum` (synthetic teaching curriculum, CC0-1.0). 
Do **not** cite the inspiration hosts as data providers for these rows.
