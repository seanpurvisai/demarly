# Set up Demarly for someone

These steps are for an AI agent that can run commands on the owner's computer. The owner pasted a line
asking you to install Demarly. Work through the steps in order and tell them what you are doing.
People can follow the same steps by hand.

## Ground rules

- Ask before you install software, stop a program or change anything outside the `demarly` folder.
- Never ask for the owner's password, and never read `.env` aloud or paste it into the chat. The owner
  types the password into their own terminal in step 3.
- Keep Demarly on `127.0.0.1`. Do not open ports or set up a tunnel unless the owner asks.
- Never run `docker compose down -v`. It deletes the workspace.
- If a step fails, show the error and stop. Do not work around it.

## 1. Check the computer

```sh
git --version
docker compose version
docker info
uv --version
```

Demarly needs Git, Docker with Compose v2.23 or newer, and [uv](https://docs.astral.sh/uv/). If one is
missing, tell the owner what it is and ask before installing it. If `docker info` fails, ask the owner to
start Docker.

## 2. Get the code

Ask where to put it, or use the home folder.

```sh
git clone https://github.com/seanpurvisai/demarly.git
cd demarly
```

If the folder already exists, do not clone over it. Ask whether to use it.

## 3. Ask the owner to choose a password

Give the owner this command to run **in their own terminal**, from the `demarly` folder. Do not run it
yourself: it waits for a hidden password.

```sh
uv run --project api python -m demarly.scripts.init_env
```

It creates `.env`, generates the encryption key and database password, and stores a hash of the owner
password. It keeps any value that is already set. Wait for the owner to say it finished with
`Added to .env`.

## 4. Start Demarly

```sh
docker compose --profile full up -d --build --wait
```

The first build takes several minutes. If port 8080 or 5433 is taken, ask the owner before setting
`DEMARLY_PORT` or `DB_PORT` in `.env`.

If the API cannot sign in to Postgres, this computer may have an older Demarly database with a different
password. Ask the owner for the old `.env`. Do not delete the volume.

## 5. Check it and hand over

```sh
curl http://localhost:8080/api/health
```

Expect `"status":"ok"`. Then tell the owner:

- Open <http://localhost:8080> and sign in with the password from step 3.
- <http://localhost:8080/dev/map> shows a sample team to explore. Its data is fictional.
- Back up `.env` somewhere private. Without `SECRETS_KEY`, saved credentials cannot be recovered.
- To connect the first agent, open **Agents** and choose **Connect an agent**. Cloud agents also need a
  public HTTPS address. See [Self-host Demarly](SELF-HOST.md#3-make-it-reachable-optional).
