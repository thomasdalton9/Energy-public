# NEWAVE replication - source probe (30 Nov 2026)

Goal: can Brazil's NEWAVE (CEPEL, long-term hydrothermal SDDP, ONS/CCEE monthly PMO) be approximated
with public data and an open SDDP solver?

## Inputs found

| Need | Source | Reachable | Notes |
|---|---|---|---|
| Full NEWAVE deck (structure) | GitHub `henriquengmail/newave-horario` (CC0), PMO Mar 2026, 24-patamar variant | yes (git) | 44 files: dger, sistema (deficit cost R$8,291.25/MWh, monthly interchange limits to 2030, market), ree (12 REEs in 4 submarkets), confhd (169 hydros), hidr (320 registry), clast/term (104 thermals), vazoes (history from 1931), cvar (alpha 15 / lambda 40), 12% discount, 2,000 synthetic series, PAR(p) order 6 |
| Reading the deck | PyPI `inewave` 1.17.2 (open source) | yes | sistema, ree, clast, confhd, hidr, term all parse |
| Monthly deck updates | CCEE decks / ONS SINtegre | NO | CCEE 403 to GitHub runners (probe 2 Oct 2026, `discovery_archive/PMO_DECK_DISCOVERY.py`); SINtegre needs a login |
| Thermal CVU per PMO revision | ONS S3 `cvu_usitermica_se` (weekly, 2005-) | yes | `cod_usinaplanejamento` = deck `codigo_usina`; Mar-2026 rev 0 equals the deck (clast + short-term overrides) for 94 of 96 plants (NORTEFLU, ARAUCARIA differ) |
| Load forecast per PMO | ONS S3 `previsaocargaglobalpmo`; EPE quadrimestral reviews (`PMO_DECK_PULL.py`) | yes | by subsystem and month |
| Stored energy / inflows per REE | ONS S3 `ear_ree_di`, `ena_ree_di` (daily) | yes | initial storage and inflow history per REE |
| Interchange flows, CMO | ONS S3 `intercambio_nacional_ho`, `cmo_se`, `cmo_tm` | yes | benchmark for the model |
| Expansion schedule | ANEEL RALIE (`PMO_DECK_RALIE.py`) | yes | |

Not reachable from the Claude sandbox (proxy): dados.ons.org.br, ons.org.br, ccee.org.br, cepel.br - use Actions.
The ONS S3 bucket (ons-aws-prod-opendata) is reachable from both.

## Not yet tested
- SDDP.jl (Julia) install and run time in GitHub Actions.
