# Contributing to Real Estate Lead Engine

Thank you for helping grow this open-core project! You can add **new regional market profiles** or **compliant lead connectors** via Pull Request without modifying `app/worker.py`.

---

## 1. Strict Compliance & Zero-Scraping Policy

Pull Requests will be **rejected** if they:
- Scrape, crawl, or automate login against restricted real estate portals (including **Zillow, Realtor.com, Redfin, MLS, MagicBricks, 99acres, or Housing.com**).
- Hardcode personal credentials, API keys, phone numbers, or customer PII.
- Bypass opt-in consent, CAN-SPAM/TCPA (US), Fair Housing (US), RERA, or DPDP Act 2023 (India) metadata checks.

Approved data sources include:
- First-party CRM exports, forms, and inbound webhooks (`CsvWebhookIntakeConnector`).
- Official municipal, county, or state **Open-Data REST/JSON APIs** (e.g., US city building permit portals, public RERA registries) using `HttpTransport` (`OpenDataRestConnector`).

---

## 2. Adding a New Market Profile (`profiles/`) — No Python Edits Needed

1. Copy `profiles/example_profile.yaml` to `profiles/<your_market>.yaml`.
2. Define your `market`, `currency`, `postal_code_pattern`, `property_types`, `transaction_statuses`, `locations`, `keywords`, `scoring_weights` (must sum to `1.0`), `thresholds`, and `compliance_fields`.
3. Validate your YAML locally by running:
   ```bash
   python -c "from app.profiles import load_market_profile; p = load_market_profile('<your_market>'); print(p.name, p.currency)"
   ```
4. Add a unit test in `app/tests/` verifying positive, negative, and postal-code matches for your profile.

---

## 3. Adding a New Community Connector (`app/connectors/community/`) — Without Touching `worker.py`

1. Create a new module in `app/connectors/community/<my_source>_connector.py`.
2. Subclass `BaseLeadConnector` from `app/connectors/community/base.py`:
   - Implement `source_name` (unique string), `market` (`us`, `india`, or `global`), and `fetch_raw(since=None, cursor=None, limit=None) -> ConnectorFetchResult`.
   - Use `validate_compliant_url(url)` for any HTTP endpoint and route outbound HTTP through `HttpTransport` (never bare `requests`/`urllib`).
   - Resolve secrets strictly via `CredentialProviderProtocol` (never hardcode keys).
3. Export your connector in `app/connectors/community/__init__.py`.
4. Register it via `register_community_connector(registry, connector)` — `CommunityLeadSourceAdapter` automatically adapts `BaseLeadConnector` to `SourceRegistry` and `SourceOpportunityPayload` with zero changes to `app/worker.py`.
5. Add unit tests using mocked `HttpTransport` / fixtures (no live network calls in `pytest`) and run `pytest` before opening your PR.

---

## 4. Licensing Notice (AGPLv3)

By submitting a Pull Request, you agree that your contribution is licensed under **AGPLv3** (with project maintainers retaining dual-licensing rights under the Commercial License described in `README.md`).
