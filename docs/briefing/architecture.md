# Daily Briefing — System Architecture

> Visual reference for the automated morning briefing, preference learning, Obsidian Second Brain, 2-page printout, Firebase feedback app, and companion podcast.

## 1. End-to-End Morning Pipeline (05:45 to 06:30 Local)

```mermaid
flowchart TD
    Sched["Linux Home Server systemd Timer (05:45 Mon-Fri, Sun Weekly)"] --> Ingest
    subgraph Ingest["Stage 1: Source Ingestion"]
        Arxiv["arXiv Connector (cs.AI, cs.LG, cs.CL, cs.SE, stat.ML, cs.DB)"]
        RSS["Curated RSS / Atom Blogs (ETag / 304 cached)"]
        HN["Hacker News + Top 3-5 Technical Comments"]
        GH["GitHub Trending & Watched Releases"]
    end

    Ingest --> RawStore[("Cloud Firestore: raw_items")]
    RawStore --> Cluster["Dedupe, Primary-Source Promotion & Clustering"]
    Cluster --> ClusterStore[("Cloud Firestore: story_clusters")]

    Vault[("Obsidian OKF Vault: Briefings/")] -->|"Pre-Synthesis Analogies & Due Recall"| Synth
    Prefs[("Cloud Firestore: preference_profiles")] -->|"Topic Weights & 15-20% Explore Budget"| Synth

    ClusterStore --> Score["Antigravity SDK Scorer Agent (Flash-Lite / Local) + Anti-Hype Filter"]
    Score --> Synth["Antigravity SDK Editorial Agent (Helium / Neon / Local) + Tools -> DailyEdition"]
    Synth --> EditionStore[("Cloud Firestore: briefings & briefing_items")]

    EditionStore --> PrintRender["2-Page Broadsheet PDF + SVG QRs"]
    PrintRender --> CUPS["CUPS / IPP Home Printer (Before 06:30)"]
    CUPS -->|"Print Failure After Retries"| SlackFallback["Slack Alert + Upload Fallback PDF"]

    EditionStore --> Script["Antigravity SDK 2-Host Scriptwriter"]
    Script --> TTS["Gemini Multi-Speaker TTS + ffmpeg (-16 LUFS)"]
    TTS --> GCS["GCS Bucket: Private Unguessable RSS + MP3"]

    EditionStore -->|"Read by Signed-In Client"| FirebaseApp["Firebase Hosting Web App (Firebase Auth)"]
    EditionStore -->|"Post-Step Consolidation"| Vault
```

## 2. Cross-Machine & 100% GCP / Firebase Topology

All live cloud state sits inside one Google Cloud / Firebase project (`Gemini API` / `Vertex AI` + `Cloud Firestore` + `Firebase Hosting & Auth` + `GCS`) so your laptop, GPU workhorse PC, Linux home server, Google Colab, and phone all read/write cleanly from anywhere. Per [ADR-003](decisions/ADR-003-antigravity-sdk-agent-harness.md), setting `BRIEFING_LLM_BACKEND` swaps the Antigravity SDK config cleanly between `LocalAgentConfig` (`gemini` API key or `vertex` ADC), `LiteRTAgentConfig` (on-device `Gemma 4 26B A4B`), and `LocalOpenAIAgentConfig` (Ollama/vLLM on the GPU Workhorse PC) without changing tools or downstream stages.

```mermaid
flowchart LR
    subgraph Machines["Your Devices & Environments"]
        Laptop["Laptop (Dev & CLI)"]
        Workhorse["Workhorse GPU PC (Evals & Local Inference)"]
        Colab["Google Colab (Notebooks & Evals)"]
        HomeServer["Linux Home Server (05:45 Cron & CUPS)"]
        Phone["Phone (Podcast App + Mobile Browser)"]
    end

    subgraph GCP["100% Google Cloud & Firebase Stack"]
        Firestore[("Cloud Firestore: Multi-Writer Live State")]
        FirebaseWeb["Firebase Hosting + Auth (Owner-Only Rules)"]
        Gemini["Gemini API / Vertex AI (Flash-Lite, Helium, Neon, TTS)"]
        GCS[("GCS Private Bucket: feed.xml + MP3s")]
    end

    subgraph Home["Home & Team Surfaces"]
        Printer["Home Network Printer (A4 Duplex)"]
        Obsidian[("Obsidian Vault: Briefings/ OKF Notes")]
        Slack["Slack Channel (Alerts & Fallback PDF)"]
    end

    Laptop <-->|"ADC / HTTPS"| Firestore
    Workhorse <-->|"ADC / HTTPS"| Firestore
    Colab <-->|"ADC / HTTPS"| Firestore
    HomeServer <-->|"ADC / HTTPS"| Firestore

    HomeServer -->|"Scoring, Synthesis, TTS"| Gemini
    HomeServer -.->|"Optional Local Backend (Ollama / vLLM / LiteRT)"| Workhorse
    Workhorse -->|"Offline Evals"| Gemini
    HomeServer -->|"Upload MP3 & feed.xml"| GCS
    Phone -->|"Auto-Sync Private RSS"| GCS
    Phone <-->|"HTTPS QR Link + Google Sign-In"| FirebaseWeb
    FirebaseWeb <-->|"Firebase SDK + firestore.rules"| Firestore
    HomeServer -->|"IPP Print Job"| Printer
    HomeServer -->|"Slack Bot API + PDF Upload"| Slack
    HomeServer <-->|"Synced Markdown"| Obsidian
    Laptop <-->|"Synced Markdown"| Obsidian
```

## 3. Cloud Firestore Data Model

```mermaid
erDiagram
    BRIEFINGS ||--o{ BRIEFING_ITEMS : "contains"
    STORY_CLUSTERS ||--o{ BRIEFING_ITEMS : "sourced_from"
    BRIEFING_ITEMS ||--o{ FEEDBACK_EVENTS : "rated_by"
    BRIEFINGS ||--o{ PIPELINE_RUNS : "logged_for"
    KB_CONCEPTS ||--o{ KB_LINKS : "analogous_to"
    KB_CONCEPTS ||--|| KB_REVIEWS : "scheduled_by"

    RAW_ITEMS {
        string id PK
        string source
        string canonical_url
        string title
        datetime published_at
    }
    STORY_CLUSTERS {
        string id PK
        string canonical_title
        string primary_url
        float aggregate_score
        datetime created_at
    }
    BRIEFINGS {
        string id PK "daily:YYYY-MM-DD or weekly:YYYY-MM-DD"
        string edition_date
        string edition_type
        int word_count
        datetime created_at
    }
    BRIEFING_ITEMS {
        string id PK
        string briefing_id FK
        string cluster_id FK
        string section
        int position
        bool is_exploration
    }
    PIPELINE_RUNS {
        string id PK
        string edition_date
        string stage
        string status
        datetime started_at
        float estimated_cost_usd
    }
    FEEDBACK_EVENTS {
        string id PK
        string briefing_item_id FK
        string signal
        string note
        datetime created_at
    }
    PREFERENCE_PROFILES {
        int version PK
        string preferred_depth
        datetime updated_at
    }
    KB_CONCEPTS {
        string slug PK
        string title
        string domains
        datetime last_seen
    }
    KB_LINKS {
        string id PK
        string source_slug FK
        string target_slug FK
        string relation_type
    }
    KB_REVIEWS {
        string slug PK
        int interval_days
        date next_review_date
    }
```

## 4. Feedback, Preference Learning & Second Brain Recall Loop

```mermaid
sequenceDiagram
    actor User as "Morning Reader"
    participant Paper as "2-Page Broadsheet PDF"
    participant Web as "Firebase Hosting Feedback App"
    participant Store as "Cloud Firestore (firestore.rules)"
    participant Vault as "Obsidian OKF Vault (Briefings/)"
    participant Engine as "Antigravity SDK Curation & Consolidation"

    User->>Paper: "Reads Deep Dives & From the Vault box"
    User->>Paper: "Scans masthead QR code"
    Paper->>Web: "Opens https://<app>.web.app/editions/YYYY-MM-DD"
    User->>Web: "Signs in once via Google (Firebase Auth)"
    User->>Web: "Taps Relevant / Not for me / Still solid + note"
    Web->>Store: "Writes feedback_events & updates kb_reviews directly"
    Note over Store,Engine: "Periodic consolidation job"
    Engine->>Store: "Reads feedback_events + current preference_profile"
    Engine->>Store: "Auto-applies versioned preference_profile (with decay)"
    Engine->>Vault: "Consolidates Deep Dives & Relevant items (skips downvoted)"
    Engine->>Store: "Syncs kb_concepts & cross-topic kb_links analogies"
    Note over Engine,Paper: "Next morning at 05:45"
    Engine->>Store: "Queries preferences, 15-20% explore budget, and due kb_reviews"
    Engine->>Paper: "Generates updated edition + Connection callouts + From the Vault"
```
