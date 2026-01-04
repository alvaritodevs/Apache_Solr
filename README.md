# Ecommerce agent (offline) + Solr demo

This repo contains a small **offline ecommerce agent** that can search and recommend items from the local datasets in `Buscador_media/data/`.

## Run the agent (CLI)

```bash
python -m Buscador_media --interactive
```

Or a one-shot query:

```bash
python -m Buscador_media "busco tv lg"
python -m Buscador_media "promociones"
python -m Buscador_media "categorias"
```

## Run the Flask app (optional)

Install dependencies:

```bash
pip install -r requirements.txt
```

Run:

```bash
python -m Buscador_media.hello
```

The app exposes:

- `POST /agent` with JSON `{"message": "..."}` to get agent responses
- `GET /local-search?q=...` for local dataset search
- `GET /solr-search?q=...` (uses Solr if available; otherwise falls back to local search)
