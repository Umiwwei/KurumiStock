# KurumiStock Stack Check (CrossCheck E2E)

- **Backend:** Java 21 + Spring Boot 4.1 with Spring Security (JWT), MyBatis-Plus (jOOQ for new code), PostgreSQL 16 + Flyway; trading events flow through a PostgreSQL Outbox with in-process consumers, optionally RocketMQ, plus Kafka for market quotes.
- **Frontend:** Vue 3 + Vite + Pinia + Element Plus single-page app in `frontend/`, consuming the backend REST API and complementing the WeChat mini-program entry.
- **Agent stack:** Python 3.12 service with FastAPI and LangGraph, traced/evaluated via Langfuse; the P0 evaluation framework lives in `agent/evals/` and the service itself starts at P1.
