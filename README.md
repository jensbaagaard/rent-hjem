# Hjem<3

A chore app for two: schedule cleaning tasks, hand them to each other on a board, see what is overdue, and get one of your partner's drawings as a reward when you finish a task.

The first time you open it, it asks for your two names. You each get half of the heart: the first becomes `Jens<2`, the second becomes `Lilla3<`.

Python standard library and SQLite only. No packages to install, no build step.

A task is one of three kinds: once (gone when done), fixed interval (due again N days after it was done), or as needed (no date, stays on the list and shows who did it last). Everything that gets done is kept in a history, shown under "Klaret" on the task tab.

When no one is home, tap the suitcase and pick the day you are back: tasks stop counting down until then, or until someone presses "Hjemme igen". A task can be set to keep counting ("Tæller videre"), for things like watering plants.

## Run locally

```sh
python3 app.py
```

Open http://localhost:8000, log in with the password (`blibblab` without settings) and type your two names. To use another password: `PASSWORD=hemmeligt python3 app.py`. Data is stored in `data/app.db`.

## Deploy on the droplet

```sh
rsync -a --exclude data --exclude .env ./ droplet:rent-hjem/
ssh droplet
cd rent-hjem
cp .env.example .env    # set PASSWORD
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
| `PEOPLE`   | Exactly two names, comma-separated. Skips the question and overrules the names already in the home |
| `PORT`     | Port to listen on (default `8000`)                   |
| `HOST`     | Address to bind (default `127.0.0.1`, `0.0.0.0` in Docker) |
| `DB`       | Path to the SQLite file (default `data/app.db`)      |

The names are asked for once and then kept in the database; the question only comes back if the home is still empty. Renaming a person afterwards, with `PEOPLE`, detaches their tasks, drawings and face, which are stored by name.

## Font

`fonts/pixelify-sans.woff2` is the Latin subset of [Pixelify Sans](https://fonts.google.com/specimen/Pixelify+Sans), licensed under the SIL Open Font License 1.1. It is served by the app; nothing is loaded from Google at runtime.
