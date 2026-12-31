# Shortcut generator

`build_shortcut.py` generates the sources of the Tapsave shortcut, one per language:
[src/Tapsave.plist](../src/Tapsave.plist) (English) and [src/Tapsave-ja.plist](../src/Tapsave-ja.plist)
(Japanese). Installing them is described in the main [README](../README.md#shortcut).

```sh
python3 shortcuts/build_shortcut.py              # write both files
python3 shortcuts/build_shortcut.py --lang ja    # only the Japanese one
python3 shortcuts/build_shortcut.py --check      # exit with 1 if a file is out of date
```

Options: `--repo owner/name` and `--branch` for forks (the shortcut installs Tapsave from there),
`--name` for a different shortcut name (with one `--lang`), and `--version` to override the shortcut
version, which is otherwise read from `update.json`.

## Translations

The texts in the code are English. `tapsave/i18n.py` translates them with a catalog per language
(`tapsave/catalog_ja.py`), where the English text is the key and `{}` stands for a part that changes.
The builder translates menu items, prompts and alerts when it builds a language, and the shortcut passes
`--lang` to every Tapsave command, so the program's messages and status screen use the same language.
Menus still record the English item, so the actions after the menus are the same for every language.

To add a language, add a catalog, its code to `LANGS` and a shortcut name to `SHORTCUT_NAMES` in
`tapsave/i18n.py`. `python3 tests/i18n_scan.py <lang>` lists the program's texts that have no
translation yet, and the tests fail while a text in the shortcut or the program is missing.
The output is deterministic, so changes to the shortcut show up as normal diffs.

## How the shortcut works

When the input contains `tapsave-result:`, it is a result sent back by a-Shell. The shortcut decodes
it, gets each file with a-Shell's Get File action, saves it to Photos, Files or the share sheet, and
stops. When the input is `tapsave-sync`, it syncs the subscriptions without showing the menu. Otherwise
it looks at the shared text (YouTube video, YouTube channel or playlist, social media, other link, or
files) and shows a short menu for it, with All options leading to the full menu. The menus only record
the chosen item; each item's actions are emitted once, after the menus. `kind_of()` mirrors the rules
in Python for the tests.

On iOS 27+ with a-Shell 2.4.2+ (checked with Get Device Details and `$APPVERSION` in the a-Shell extension),
commands run with Execute Long Command: in the background, with `tapsave --progress` reporting progress
through a-Shell's `progress` command and printing the result as the action's output. Otherwise commands run
in the a-Shell app through the Execute Command action, with the shared text passed in Base64. If Tapsave is not installed yet, the same command downloads and runs `bootstrap.py` instead.
The link tools first try to run inside the a-Shell extension, so that the app does not have to open.
Sharing photos without location is done by the shortcut alone.

a-Shell's Shortcuts actions can only access a-Shell's shared folder, `$SHORTCUTS`, not `~/Documents`.
Finished files are therefore written to `$SHORTCUTS/tapsave-outbox`, files to convert are copied in with
the Put File action, and Tapsave keeps a copy of itself in `$SHORTCUTS/tapsave` for the extension.

Results are `tapsave-result:` followed by base64url-encoded JSON, padded with spaces so that the
encoding never contains `=`. The shortcut replaces `-` with `+` and `_` with `/` before decoding. See
`tapsave/shortcut.py`.
