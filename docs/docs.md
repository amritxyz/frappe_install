# frappe_install.py: script report

An interactive terminal tool that sets up a new Frappe site. It works like `archinstall`: you pick options in a menu, review the plan, confirm, and it runs the `bench` commands for you. It replaces the original bash script (`new-site`, install ERPNext, install custom apps, nginx, Let's Encrypt).

- **Language / dependencies:** Python 3.9+, standard library only (`curses` is built in on Linux).
- **Size:** about 700 lines in one file.

## Usage

```
./frappe_install.py                  run it
./frappe_install.py --dry-run        print the commands, run nothing
./frappe_install.py --git-url        allow adding apps by git URL
./frappe_install.py --presets FILE   use another presets file
./frappe_install.py --init-presets   write an example presets file
```

`BENCH_DIR` sets the starting bench folder. The default is `~/frappe-bench`.

## How a run goes

1. **Menu.** Set the site, passwords, preset, ERPNext, apps, and deploy options.
2. **Install.** The script checks the settings. If something is wrong, it shows the first problem and stays in the menu.
3. **Plan.** It prints every command, with passwords hidden, and asks `Proceed? [y/N]`.
4. **Run.** Each step runs inside the bench folder. If one fails, you choose `[r]etry / [s]kip / [a]bort`.

## The menu

| Row                    | What it does                                                                       |
|------------------------|------------------------------------------------------------------------------------|
| Bench directory        | Where the bench lives. `~` is expanded. The app list refreshes when you change it. |
| Site name              | The site domain. Required.                                                         |
| MariaDB root password  | Hidden while typing. Starts as `tuna`.                                             |
| Administrator password | Hidden while typing. Starts as `admin`.                                            |
| Preset                 | Cycles through presets from the JSON file. Ticks the options below for you.        |
| ERPNext                | Tick to install ERPNext. Shows `exists` or `not exists`.                           |
| ERPNext version        | `default`, `version-15` or `version-16`. See below.                                |
| Apps                   | One tickable row per app in the bench, each with its status.                       |
| + Add app              | Only shown when the git feature is on.                                             |
| Production (nginx)     | Tick to set up and reload nginx.                                                   |
| Let's Encrypt          | Tick to issue a certificate.                                                       |
| Install / Abort        | Start, or quit.                                                                    |

### Status labels

Every app and ERPNext shows `exists (branch)` in green or `not exists` in red. The words are there too if the terminal has no colours.

### Where the app list comes from

The bench's own `sites/apps.txt`, in install order. If that file is missing, it falls back to the `apps/` folder. Only apps with a real folder in `apps/` are listed. `frappe` and `erpnext` are left out because ERPNext has its own row.

## ERPNext version

Some servers run version 15 and others run 16, in a multi-tenant setup, so pinning a version can cause conflicts. The default therefore adds no version flag.

| Choice | Behaviour |
|---|---|
| `default` (starting choice) | ERPNext already in the bench: no fetch, just `install-app erpnext`. Not in the bench: `bench get-app erpnext`, with no `--branch`. No version checks. |
| `version-15` / `version-16` | Not in the bench: `bench get-app --branch <version> erpnext`. Install is blocked if the version doesn't match the bench's frappe or the ERPNext already there. |

## Presets

Picking a preset only sets the ticks (ERPNext, its version, apps, and optionally production and Let's Encrypt). You can change anything afterwards. Going back to `(none)` clears all ticks and any preset-only apps, and lists every app in the bench unticked. It leaves the version row and the production and Let's Encrypt options alone.

**File:** `~/.frappe_presets.json`, or any path given with `--presets`. It must be standard JSON (no comments).

```json
{
  "presets": {
    "_todo": "keys starting with _ are ignored, use them for notes",
    "Sajha Menu POS": {
      "erpnext": true,
      "version": "version-16",
      "apps": ["sajha_menu", "tunahms", "whitelabel"],
      "production": false,
      "letsencrypt": false
    },
    "ERPNext only": { "erpnext": true, "apps": [] }
  }
}
```

- `version`, `production` and `letsencrypt` are optional. A missing `version` leaves the row on `default`. `"default"` is also accepted.
- Listing `erpnext` or `erp_next` inside `apps` ticks ERPNext.
- An app can be `{"name": "x", "url": "..."}`. The URL is only used when the git feature is on.
- If a preset app isn't in the bench, it shows ticked with `not exists`. Install is blocked until you untick it.

**File problems never crash the script.** A missing file shows built-in example presets. A broken file shows a message under the title, for example `frappe-presets.json line 3: Expecting property name enclosed in double quotes (JSON has no comments)`. A bad individual preset is skipped.

## Keys

The screen has a vim-style mode badge at the bottom.

**NORMAL**

| Key                   | Action                                           |
|-----------------------|--------------------------------------------------|
| `j` / `k` or arrows   | Move                                             |
| `Enter`, `Space`, `i` | Edit, tick, or cycle                             |
| `h` / `l` or arrows   | Previous / next on choice rows (preset, version) |
| `g` / `G`             | Top / bottom                                     |
| `q` or `Ctrl+C`       | Quit                                             |

**INSERT** (typing in a field)

| Key                                  | Action                                    |
|--------------------------------------|-------------------------------------------|
| `Enter`                              | Save. An empty entry keeps the old value. |
| `Esc` or `Ctrl+C`                    | Cancel the edit only                      |
| `Ctrl+U` / `Ctrl+W`                  | Clear to start / delete a word            |
| Arrows, Home, End, Backspace, Delete | Edit as usual                             |

Passwords keep any spaces you type.

## Commands it runs

In this order, skipping what isn't needed:

1. `bench get-app [--branch <version>] erpnext` (only if ERPNext isn't in the bench)
2. `bench get-app <git url>` for ticked apps with a URL (only with the git feature on)
3. `bench new-site <site> --mariadb-root-password … --admin-password …`
4. `bench --site <site> install-app erpnext`
5. `bench --site <site> install-app <app>` for each ticked app
6. `sudo bench setup nginx --yes`, then `sudo systemctl reload nginx`
7. `sudo bench setup lets-encrypt <site>`

## Checks before install

The Install row refuses to continue if any of these fail:

- The bench directory doesn't exist.
- The site name or either password is empty.
- A ticked app isn't in the bench (and has no usable git URL).
- A pinned ERPNext version doesn't match the bench's frappe or its existing ERPNext.

## Robustness

- The menu scrolls on short terminals and handles window resizing.
- Drawing off-screen can't crash it.
- `Ctrl+D` at a prompt aborts cleanly.
- A missing `bench` command goes to the retry/skip/abort prompt.
- The script needs an interactive terminal and refuses to run otherwise.

## Known limits

- **Passwords on the command line.** `bench new-site` receives the passwords as arguments, so they are visible in `ps` to other users on the machine while it runs. The plan output hides them, but the process list does not.
- **Default passwords.** `tuna` and `admin` are the starting values. Change them in the menu for real sites.
- **Existing site.** It doesn't check whether the site name already exists. `new-site` would fail and you'd get the retry/skip/abort prompt.
- **No supervisor step.** Production only does nginx, like the original script.
- **Git URL feature is off by default.** Turn it on with `ENABLE_GIT_URL = True` at the top of the file or the `--git-url` flag.
- **Only two pinned versions.** The list is `ERPNEXT_VERSIONS` near the top of the script.

## Testing

Tested by driving the script in a real terminal (tmux) against fake bench folders: menu navigation, INSERT/NORMAL modes, Esc and Ctrl+C cancel, tick and untick, presets (good, broken and missing files), exists / not exists status, all three version choices and their blocking rules, short-terminal scrolling, `--dry-run` plans, and the retry/skip prompts using a missing `bench`. **It has not been run against a real bench, a real MariaDB, or a real multi-tenant server.** Try `--dry-run` on a real server first.
