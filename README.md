# Livi Jewelry — Мобильный веб-кабинет

Защищённый паролем мобильный веб-кабинет для управления каталогом [livijewelry.kz](https://livijewelry.kz).

## Переменные окружения (Railway)

- `ADMIN_PASSWORD` — пароль для входа в кабинет
- `GITHUB_TOKEN` — GitHub токен с правом `push` в `leonkanadec37-jpg/leonkanadec37-jpg.github.io`
- `SITE_REPO_URL` — по умолчанию `https://github.com/leonkanadec37-jpg/leonkanadec37-jpg.github.io.git`
- `SITE_REPO_BRANCH` — по умолчанию `main`
- `DATA_DIR` — путь к Volume (`/data`)

## Локальный запуск и тесты

```bash
pip install -r requirements.txt
pytest -v
```
