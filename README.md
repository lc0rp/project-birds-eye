# Birds Eye

Birds Eye is a local project-status tracker for keeping an operational view of projects across folders, GitHub repositories, worklogs, and manual updates.

It is intentionally dependency-free: Python standard library backend, SQLite persistence, and a static browser UI.

## Run

```sh
python3 -m birdseye.server --scan --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765`.

To expose it on Tailscale from this Mac:

```sh
HOST=0.0.0.0 PORT=8765 python3 -m birdseye.server --scan
```

Open `http://100.64.0.1:8765` from another device on the tailnet.

For a persistent Mac service, load the LaunchAgent:

```sh
cp ops/com.example.birds-eye.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/501 ~/Library/LaunchAgents/com.example.birds-eye.plist
launchctl enable gui/501/com.example.birds-eye
```

LaunchAgent logs are written to:

- `/path/to/dev/birds-eye/data/birds-eye-launchd.out.log`
- `/path/to/dev/birds-eye/data/birds-eye-launchd.err.log`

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
