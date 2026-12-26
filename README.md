# Real Estate Lead Engine (US & India)

An open-core, config-driven real estate lead discovery, deduplication, compliance, and scoring engine built on a decoupled worker + FastAPI + Supabase PostgreSQL architecture—adapted for both **United States (USD)** and **India (INR / RERA)** markets.

---

## 1. Dual Licensing Model

This project uses an **open-core dual-license model**:

* **GNU Affero General Public License v3.0 (AGPLv3)** — Free for **individual creators, solo researchers, students, and open-source contributors**. Under AGPLv3, if you run a modified or network-accessible version, you must make the corresponding source code available under AGPLv3. See [LICENSE](LICENSE).
* **Commercial License** — **Required for US and India real estate agencies, brokerages, developer teams, or SaaS operators** running the platform privately over an internal network or as a hosted commercial service without disclosing proprietary modifications under AGPLv3. Contact `hello@flamica.com` or visit `https://flamica.com/contact/` for commercial licensing.

---

## 2. Architecture & Market Profiles

* **Config-Driven Market Profiles (`profiles/`):**
  * `profiles/us_real_estate.yaml` — US metros, ZIP code validation (`^\d{5}(?:-\d{4})?$`), USD thresholds (`min_permit_value_usd`), commercial/residential/multifamily property types, and brokerage hiring / building permit signals.
  * `profiles/india_real_estate.yaml` — Indian cities/micro-markets (Bengaluru, Mumbai, Pune, Hyderabad, Gurugram, Noida), 6-digit PIN validation (`^[1-9]\d{5}$`), INR lakhs/crores normalization, RERA registration ID/authority signals, and ready-to-move / under-construction / Grade-A office keywords.
  * `profiles/example_profile.yaml` — Starter template for community-contributed regions.
* **Compliant Pluggable Connectors (`app/connectors/community/`):**
  * `BaseLeadConnector` + `CommunityLeadSourceAdapter` + `register_community_connector()` plug straight into the existing `SourceRegistry` and Supabase persistence pipeline **without altering `app/worker.py`**.
  * `CsvWebhookIntakeConnector` — Ingests an agency's own CRM CSV exports or inbound webhook JSON leads.
  * `OpenDataRestConnector` — Template for public municipal **US building permit JSON APIs** and **India state RERA public JSON registries** via `HttpTransport`, with a strict blocklist rejecting restricted portal domains.
* **Core Platform:** Keeps `SourceRegistry`, `RawDocumentRepository` (`23505` / HTTP `409` deduplication), `DocumentPersistenceService`, `app/worker.py` (with capped exponential backoff on startup DNS failures), FastAPI UI (`app/main.py` / `frontend/`), and Supabase migrations (`supabase/migrations/`) intact.

---

## 3. Compliance & Zero-Scraping Policy

This repository **does not** scrape, crawl, or automate access to restricted portals (Zillow, Realtor.com, Redfin, MLS, MagicBricks, 99acres, or Housing.com).

Operators are responsible for regional outreach and data-handling compliance:

### United States Compliance Notes
* **CAN-SPAM Act:** Commercial emails must include accurate header info, non-deceptive subjects, a valid physical postal address, and a clear opt-out mechanism honored promptly.
* **TCPA (Telephone Consumer Protection Act):** Automated calls or SMS outreach require prior express written consent; honor National/Internal Do-Not-Call (DNC) lists.
* **Fair Housing Act:** Never filter, score, target, or exclude leads using protected classes (race, color, national origin, religion, sex, familial status, or disability). Scoring weights must evaluate objective property, permit, location, and business signals only.

### India Compliance Notes
* **RERA (Real Estate Regulatory Authority):** Verify project/agent RERA registration numbers (`rera_registration_id` / state authority such as MahaRERA, K-RERA, HRERA, UP-RERA) before marketing under-construction inventory and disclose registration IDs in commercial communications.
* **DPDP Act 2023 (Digital Personal Data Protection Act):** Collect and process personal contact records only on a lawful basis (verifiable opt-in consent via `dpdp_consent`), limit data usage to the stated real estate inquiry purpose, and support withdrawal/erasure requests.
* **TRAI DND / DLT:** Respect Do-Not-Disturb (`dnd_checked`) preferences and registered DLT templates for commercial SMS/voice outreach in India.

---

## 4. Quickstart

1. **Configure environment variables:**
   ```bash
   cp .env.example .env
   # Set SUPABASE_URL, SUPABASE_KEY (or SUPABASE_SERVICE_ROLE_KEY),
   # and ACTIVE_PROFILE=us_real_estate or india_real_estate
   ```
2. **Load a market profile & score a lead:**
   ```python
   from app.profiles import ProfileLeadScorer, load_market_profile

   profile = load_market_profile()  # reads ACTIVE_PROFILE from .env
   scorer = ProfileLeadScorer(profile)
   result = scorer.score_record({
       "id": "lead-1",
       "title": "Commercial Lease & Building Permit Expansion",
       "location": "Austin, TX",
       "zip_code": "78701",
       "permit_value_usd": 650000,
   })
   ```
3. **Run tests:**
   ```bash
   pytest
   ```
