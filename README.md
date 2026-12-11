# Rent Hjem

A chore app for two: schedule cleaning tasks, hand them to each other on a board, see what is overdue, and get one of your partner's drawings as a reward when you finish a task.

Python standard library and SQLite only. No packages to install, no build step.

A task is one of three kinds: once (gone when done), fixed interval (due again N days after it was done), or as needed (no date, stays on the list and shows who did it last). Everything that gets done is kept in a history, shown under "Klaret" on the task tab.

## Run locally

```sh
python3 app.py
```

Open http://localhost:8000. Data is stored in `data/app.db`.

Without settings the names are `Jens<2` and `Lilla3<` and the password is `blibblab`. To use others: `PASSWORD=hemmeligt PEOPLE='Jens<2,Lilla3<' python3 app.py`.

## Deploy on the droplet

```sh
rsync -a --exclude data --exclude .env ./ droplet:rent-hjem/
ssh droplet
cd rent-hjem
cp .env.example .env    # optional: set PASSWORD and the two names in PEOPLE
docker compose up -d --build
```

The app listens on `127.0.0.1:8000`. Point your reverse proxy at it.

Caddy:

```
rent.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

nginx:

```
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 5m;
}
```

`X-Forwarded-Proto: https` makes the login cookie `Secure`. Caddy sends it by default.

On the phone, open the site and choose "Add to Home Screen" to get it as an app icon.

## Backup

```sh
docker compose cp app:/data/app.db ./backup.db
```

## Tests

```sh
python3 -m unittest
```

## Settings

| Variable   | Meaning                                              |
|------------|------------------------------------------------------|
| `PASSWORD` | The shared household password (default `blibblab`)   |
| `PEOPLE`   | Exactly two names, comma-separated (default `Jens<2,Lilla3<`) |
| `PORT`     | Port to listen on (default `8000`)                   |
| `HOST`     | Address to bind (default `127.0.0.1`, `0.0.0.0` in Docker) |
| `DB`       | Path to the SQLite file (default `data/app.db`)      |

Renaming a person in `PEOPLE` later detaches their tasks, drawings and face, which are stored by name.

## Font

`fonts/pixelify-sans.woff2` is the Latin subset of [Pixelify Sans](https://fonts.google.com/specimen/Pixelify+Sans), licensed under the SIL Open Font License 1.1. It is served by the app; nothing is loaded from Google at runtime.
