# Liga: backend + admin
1. `cp .env.example .env` y edita ADMIN_PASSWORD / JWT_SECRET
2. `docker compose up --build`
3. Admin (PWA): http://localhost:8000/admin/ · Docs de la API: http://localhost:8000/docs
Sin Docker: `pip install -r requirements.txt && uvicorn app.main:app --reload` (usa SQLite local).
Para instalar la PWA en el teléfono se necesita HTTPS (despliega o usa un túnel).
