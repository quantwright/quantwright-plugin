# Lockbox (optional, your own computer only)

A separate step you run yourself with `sudo`. It is not part of the plugin: the plugin never installs it, offers it or runs it, and nothing in the kit asks for a password.

Read `quantwright-lockbox.py` first. It shows each file before writing it, and asks once.

- Install: `sudo python3 quantwright-lockbox.py install --kit <kit folder> --tv-server <name>` (add `--codex` for Codex).
- Remove: `sudo python3 quantwright-lockbox.py remove`.

When it is in place, the lab's guard line says: "Installed as an admin policy: your assistant can't change it without your administrator password. An administrator can still edit or remove it; it isn't applied on WSL, in cloud sessions or in other tools."
