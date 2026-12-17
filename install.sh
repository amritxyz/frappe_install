#!/bin/sh

SCRIPT_FILE="$HOME/.local/bin/frappe_install.py"
SCRIPT_URL="https://raw.githubusercontent.com/amritxyz/frappe_install/refs/heads/main/src/frappe_install.py"

if [ -f "$SCRIPT_FILE" ]; then
	chmod -x "$SCRIPT_FILE"
	mv "$SCRIPT_FILE" "$SCRIPT_FILE.bak"
fi

wget "$SCRIPT_URL" -O "$SCRIPT_FILE"
if [ $? -ne 0 ]; then
	printf 'Error: failed to install script.\n'
	exit 1
fi

chmod +x "$SCRIPT_FILE"

printf 'Export $PATH inside bashrc or profile:\n\texport PATH="$PATH:$HOME/.local/bin"\n'
