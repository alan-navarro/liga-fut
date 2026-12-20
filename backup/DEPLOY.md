# Publicar la liga (HTTPS) e instalar las apps en el teléfono

Resultado: `https://TU-APP.onrender.com/admin/` y `/arbitro/`, instalables como app.

## 1. Base de datos (Neon, gratis)
1. Crea cuenta en neon.tech → New Project (región AWS us-west-2 / Oregon).
2. Copia la **connection string** (`postgresql://...`). Esa es tu `DATABASE_URL`.

## 2. Código en GitHub
```bash
cd liga
git init && git add . && git commit -m "Liga"
# crea un repo PRIVADO vacío en github.com y:
git remote add origin git@github.com:TU_USUARIO/liga.git
git push -u origin main
```

## 3. API en Render (gratis)
1. render.com → New → **Blueprint** → elige tu repo (usa `render.yaml`).
2. Te pedirá `DATABASE_URL` (pega la de Neon) y `ADMIN_PASSWORD` (elige una buena).
3. Espera el deploy. Abre `https://TU-APP.onrender.com/admin/`.

## 4. Instalar en el teléfono
- **iPhone (Safari):** abre la dirección → Compartir → *Añadir a pantalla de inicio*.
- **Android (Chrome):** menú ⋮ → *Instalar app*.
- Haz lo mismo con `/arbitro/` (tiene su propio ícono: tarjetas amarilla y roja).

## Notas
- Plan gratis de Render: la API se duerme tras ~15 min sin uso y la primera carga tarda ~1 min. Abre la app unos minutos antes del partido (o pasa al plan de pago ~7 USD/mes).
- Sin Alembic todavía: si cambia el modelo de datos habrá que migrar a mano.
