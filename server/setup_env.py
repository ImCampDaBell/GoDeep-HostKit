#!/usr/bin/env python3
"""First-run helper: create server/.env from .env.example with fresh secrets.

Safe to run every start: an existing .env is left untouched except that blank
EDITOR_PASSWORD / EDITOR_SECRET lines are filled in.
"""
import os
import secrets

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(HERE, ".env")
EXAMPLE = os.path.join(HERE, ".env.example")


def main() -> None:
    if not os.path.exists(ENV):
        with open(EXAMPLE, encoding="utf-8") as f:
            text = f.read()
        text = text.replace("EDITOR_PASSWORD=", "EDITOR_PASSWORD=" + secrets.token_urlsafe(12), 1)
        text = text.replace("EDITOR_SECRET=", "EDITOR_SECRET=" + secrets.token_hex(24), 1)
        with open(ENV, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("created server/.env (editor password is in EDITOR_PASSWORD)")
        return

    with open(ENV, encoding="utf-8") as f:
        lines = f.readlines()
    changed = False
    password = ""
    for i, raw in enumerate(lines):
        s = raw.rstrip("\r\n")
        if s.startswith("EDITOR_PASSWORD=") and not s.split("=", 1)[1].strip():
            lines[i] = "EDITOR_PASSWORD=" + secrets.token_urlsafe(12) + "\n"
            changed = True
            s = lines[i].rstrip("\r\n")
        if s.startswith("EDITOR_SECRET=") and not s.split("=", 1)[1].strip():
            lines[i] = "EDITOR_SECRET=" + secrets.token_hex(24) + "\n"
            changed = True
        if s.startswith("EDITOR_PASSWORD="):
            password = s.split("=", 1)[1].strip()
    if changed:
        with open(ENV, "w", encoding="utf-8", newline="\n") as f:
            f.writelines(lines)
        print("filled in missing EDITOR_PASSWORD / EDITOR_SECRET in server/.env")
    if password:
        print(f"editor password: {password}")


if __name__ == "__main__":
    main()
