# Birds Eye View

If you start more projects than you can finish, you invetivably end up with a graveyard of folders, GitHub repositories, worklogs, and random files in various states of fermentation - some are zombies, some are fossils. You may not remember where everything is and wish you could do an intelligent scan of it all. Birds Eye View does just that. It turns your mess of folders into an operational project view, complete with status, last active markers, prioritization based on various criteria, and bulk actions.

It is intentionally dependency-free: Python standard library backend, SQLite persistence, and a static browser UI.

## Run

```sh
cp .env.example .env
set -a
source .env
set +a
python3 -m birdseye.server --scan --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765`.

Keep project roots, database locations, and bind addresses in the ignored `.env`
file. Use `BIRDS_EYE_ROOTS` with the platform path separator (`:` on macOS/Linux).

## Commands

```sh
python3 -m birdseye.scanner --root ~/dev --root ~/work
python3 -m unittest discover -s tests
```

## Data

Runtime data is stored in `data/birds-eye.sqlite`. It is ignored by git.

## Archive Behavior

Archiving a project from Birds Eye follows the PARA convention:

1. Create `4-Archive` next to the project folder if it does not already exist.
2. Write `BIRDS_EYE_STATUS.md` inside the project folder with the archive date, reason, and `Archived by Birds Eye`.
3. Move the project folder into the sibling `4-Archive` directory.
4. Mark the project as `Archived` in Birds Eye and update its folder source to the new path.

## Resource Behavior

Marking a project as a resource follows the PARA convention for reference material:

1. Create `3-Resources` next to the project folder if it does not already exist.
2. Write `BIRDS_EYE_STATUS.md` inside the folder with `Status: Resource`.
3. Move the folder into the sibling `3-Resources` directory.
4. Remove the item from Birds Eye so it no longer appears in the project tracker.
