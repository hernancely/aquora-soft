# Atomic templates skeleton (Django + HTMX + Tailwind)

Base partials, **all names in English**. Composition flows one way only:
atom → molecule → organism → layout → page.

```
templates/
  atoms/        status_badge · button · text_input · select_field · avatar · nav_item
  molecules/    form_field · kpi_card · search_box · paginator · client_row
  organisms/    clients_table · client_modal · invoice_detail · sidebar
  layouts/      base.html · module_layout.html        (TODO)
  pages/        dashboard.html · clients.html · …      (TODO)
```

## Rules to keep it clean
1. **One-way dependency.** An atom never includes a molecule. Never the reverse.
2. **Atoms have no business logic.** `status_badge` only receives `label`+`tone`; it does not
   know what an invoice is. All calculations/states/permissions live in the backend
   (`billing/services.py`, views, decorators) — never in templates.
3. **No duplicated markup.** If you copy a block twice, extract an atom/molecule.

## HTMX wiring
- The **organism** is the HTMX swap unit. Ex: filtering clients re-renders only
  `organisms/clients_table.html` (id `#clients-table`) and HTMX swaps it (`hx-swap="outerHTML"`).
- Modals render into a `#modal` container; drawers into `#drawer`. On success, the create/update
  view returns the refreshed table (use `HX-Retarget`/`HX-Reswap` headers if needed) and clears
  the modal.
- `paginator` and `search_box` already emit `hx-get` against the list endpoint.

## Naming map (Spanish model fields → English UI)
Model fields stay as defined in the main README (`nombre`, `documento`, `zona`, `estrato`,
`subsidio`, `activo`…). The templates only translate **visible labels** to English and expect a
few view-computed helpers on each object:
- `overdue_count`  → annotated count of VENCIDA invoices
- `zona_tone`      → "lime" (Rural) / "sky" (Urban) for the badge
- invoice dict `inv` → output of `calcular_factura(...)` plus display/status fields (see
  `organisms/invoice_detail.html` header for the full contract).

## Still to build (replicate the same pattern)
- `organisms/topbar.html`, `layouts/base.html` (sidebar + topbar + `{% block content %}`),
  `layouts/module_layout.html` (filter bar + table slot).
- `pages/dashboard.html` (grid of `kpi_card` + cartera alerts + recent payments),
  `pages/clients.html` (search_box + `#clients-table`), then meters / periods / invoices /
  payments / admin following the clients example.
- `molecules/`: `meter_row`, `invoice_row`, `payment_row`, `user_row` (clone `client_row`).
- `organisms/`: `meter_modal`, `reading_modal`, `period_modal`, `payment_modal`,
  `cancel_payment_modal`, `user_modal`, `tariff_config_form`, `close_period_summary`.
