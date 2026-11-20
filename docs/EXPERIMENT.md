# Experiment

- **name:** `jev_paper_G_net_fees_residual_7d_2026_11`
- **campaign_id:** `G_net_fees_residual_7d` (7 days; start/end stamped at launch in `out/campaign.json` and `logs/campaigns/`)
- **iteration:** 11
- **primary_by_market:** crypto `exp_G_regime_mr` · stock `exp_A_short` (RTH only)
- **crypto ledgers:** G (primary), A, F, H (Jev) · `R_residual`, `R_residual_long` (non-Jev residual stat-arb) · `BASE_random_primary`, `BASE_random_R`, `BASE_cash`
- **stock ledgers:** A (primary), F, G, H · `BASE_random_primary`, `BASE_cash`
- **dropped:** B, C, D, E
- **costs (per side, every fill, on top of bid/ask crossing):** crypto low 10+5bp · mid 25+5bp · retail 60+5bp; stock low 0.3+2bp · mid 0.3+3.5bp · retail 0.3+5bp
- **success (fixed in advance):** net PnL beats `BASE_cash` AND matched random baseline under BOTH retail and low costs, AND retail-net positive on ≥4/7 daily windows.
- **lessons_ref:** docs/strategy-iteration-log.md — iteration 36

Launch: `OPENROUTER_API_KEY=... scripts/start_campaign.sh` (refuses if the key check fails). Paper only.
