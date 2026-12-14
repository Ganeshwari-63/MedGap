# MedGap — Gaps Found Early.

MedGap is a medicine supply monitoring website. A new workspace starts empty: create an account, then add suppliers, medicines, care locations, stock, sales history, and delivery records from **Workspace setup**.

## Start

From this folder, run:

```powershell
docker compose up --build
```

Open the website at [http://localhost:5173](http://localhost:5173). The local email inbox is at [http://localhost:8025](http://localhost:8025); password reset and email verification links appear there during local development. To send messages to real email addresses, set your provider's SMTP host, port, sender, username, password, and TLS setting in `.env`.

Copy `.env.example` to `.env` if you want to customize local credentials. Do not share a `.env` file or use its local defaults for a public deployment.

## First use

1. Select **Create an account** and register with your name, email, and password.
2. Open **Workspace setup** from the sidebar.
3. Add suppliers, medicines, care locations, stock positions, and any sales or delivery history you have.
4. Use Forecasting, Supplier network, Recommendations, and Medicine availability as your records grow.

The application automatically removes records from the earlier preloaded demo on its next startup. Your new account and any records you enter are retained. To stop the services, press `Ctrl+C` or run `docker compose down`; avoid `docker compose down -v` unless you intend to erase all saved workspace data.

## Project structure

```text
backend/medgap/       FastAPI routes, authentication, database clients
frontend/src/         React pages, responsive layout, and API client
docker-compose.yml    Website, API, and supporting services
.env.example          Local configuration template
```
