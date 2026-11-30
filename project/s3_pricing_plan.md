# Plan: priced estimate (estimation prompt 2.0.0)

Date: 2026-11-29

## Goal

Give the estimate a price. The model estimates the work and proposes a team. The user sets every price, and the frontend calculates the total.

## Decisions

| # | Decision |
|---|---|
| P1 | Every task has one role from a fixed list. Work that needs two roles is split into two tasks. |
| P2 | The `Contingency` phase is replaced by a `contingency` field (`percent`, `reason`). It is the buffer. |
| P3 | `team` stays in `EstimationOutputData`. The model proposes how many people of each role can work in parallel, and bases the weeks on that team, considering dependencies. |
| P4 | The model suggests no prices. Rates and costs stay in the frontend and are never sent to the backend or the model. |
| P5 | One currency: US dollars (USD). Money is calculated with `Decimal`. |
| P6 | Rates are what the client pays: margin included, taxes excluded. |
| P7 | A missing rate never counts as 0. The price is shown as incomplete, and the download stays possible with that mark. |
| P8 | People and full-time or part-time do not change the price. |
| P9 | Nothing is saved: reloading the page clears rates, costs and edits. |

## Roles

Tech lead, Full-stack developer, Backend developer, Frontend developer, Mobile developer, Data engineer, AI engineer, DevOps engineer, Product designer, QA engineer, Project manager.

The backend defines the list (`app/schemas/estimation.py`). The frontend keeps a copy, since it cannot import the backend, and a test fails if the two differ.

## Model response (output contract 2.0.0)

```json
{
  "phases": [{"name": "Backend", "tasks": [{"name": "REST API", "role": "Full-stack developer", "hours": 40}]}],
  "team": [{"role": "Full-stack developer", "count": 2, "part_time": false}],
  "duration": {"min_weeks": 14, "max_weeks": 16},
  "contingency": {"percent": 15, "reason": "ERP integration and data quality risks"}
}
```

The backend rejects a reply when a team role is repeated, a task role is not in the team, or a team role has no task. It is reported as any other invalid reply (502).

The backend computes `task_hours`, `contingency_hours` and `total_hours` (task hours plus contingency).

## Calculations (frontend)

- Labor = sum over roles of task hours × hourly rate
- Contingency price = labor × contingency percentage
- Total = labor + contingency price + other costs

Each line is rounded to cents, and the total adds the rounded lines. Applying the percentage to labor prices the contingency hours at the hour-weighted average rate. Contingency does not apply to other costs.

**Minimum weeks by capacity**, for the busiest role:

    role hours × (1 + contingency %) ÷ (people × weekly hours), rounded up

Weekly hours: 40 full-time, 20 part-time. It is a lower limit that ignores dependencies, meetings and holidays. If the maximum weeks are below it, the screen warns, changes nothing and does not block the download.

## Screen

1. **Phases and Tasks:** one table per phase with task, role and hours. Add and delete phases.
2. **Team:** role, hours, hourly rate (USD), people, full-time or part-time. A role assigned to a task but not in the team is added as one full-time person with no rate. A role with no tasks leaves the table and does not affect price or capacity. Its settings return if it is used again.
3. **Contingency:** editable percentage, the model's reason, hours and price.
4. **Other Costs:** initially empty table with description and amount (USD). Each amount is the total included in the project price.
5. **Time:** task hours, total hours, minimum and maximum weeks, capacity warning.
6. **Price:** labor, contingency, other costs and total.

The Markdown download has the same sections.

## Steps

- [x] 1. Schema: roles, `Task.role`, `Contingency`, team checks, hour totals. Update the text estimate.
- [x] 2. Prompt `estimation_2_0_0.json`: new instructions, example with roles, log entry. Set it as active.
- [x] 3. Mock adapter, backend tests and backend README.
- [x] 4. Frontend rules and pricing modules, with tests. Check the API reply for `contingency`.
- [x] 5. Screen and Markdown download. Add new modules to the frontend `Dockerfile`.
- [x] 6. Check: lint, format and tests on both sides, and a browser run with the mock.
- [ ] 7. **By hand (billed):** compare real estimates between 1.2.0 and 2.0.0: roles, hours, contingency, team and weeks, and how often a reply fails the team checks.

Backend and frontend must be released together.

## Risks

- **One example in the prompt.** The model may copy its roles or its mistakes. Its team has no backend, frontend, mobile, data, AI or DevOps role.
- **Strict team checks.** An inconsistent reply fails the request after the call is billed. Invalid replies are not retried on the fallback provider. Step 7 measures how often this happens.
- **Role list.** Work that fits no role gets the closest one. Custom roles are not supported.

## Out of scope

Rate card, saving estimates, backend price calculation, other currencies, taxes and margin settings, monthly running costs, a project summary, model suggestions for costs.
