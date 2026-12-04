#!/bin/bash
# Installs tg-wrapped 0.1.0 into a Dictator VM. The plugin's setup block downloads this file,
# checks its SHA-256 and runs it. Written by tools/build_dictator_plugin.py; safe to run again.
set -eo pipefail
BASE="${TG_WRAPPED_BASE:-https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/73c8277785f22723a15a6f302942a3b98516874f/skills/tg-wrapped}"
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D/scripts" "$D/assets/fonts" "$D/references" "$HOME/.local/bin"
ok() { echo "$1  $2" | sha256sum -c --quiet - >/dev/null 2>&1; }
get() {  # path under BASE, sha256
  ok "$2" "$D/$1" && return 0
  curl -fsSL --max-time 90 "$BASE/$1" -o "$D/$1.new" && ok "$2" "$D/$1.new" && mv "$D/$1.new" "$D/$1"
}

get scripts/wrapped.py 7faed8700b78531090d9d643beb2350224358d6138fdcddfd3bb27efac1f9c0d || { echo "tg-wrapped: could not download wrapped.py"; exit 1; }
get references/collect.md 1dcff00fb45e5571174626e0a81570394153eba3dbb43105d9bd0fc2eb4463f9 || { echo "tg-wrapped: could not download collect.md"; exit 1; }

# Fonts are optional: without them the card still renders, in a system font.
if [ -z "${TG_WRAPPED_OFFLINE:-}" ]; then
  get assets/fonts/Onest-cyrillic.woff2 68e5e01d6265bd68967746d4f5a9d18d0e6cbb5d15583c7082d6384ab1229b27 || echo "tg-wrapped: Onest-cyrillic.woff2 not downloaded"
  get assets/fonts/Onest-latin.woff2 052df74533250c2e0ca0c4bdd32de594e107d99c1648e63820ef9c6142067828 || echo "tg-wrapped: Onest-latin.woff2 not downloaded"
  get assets/fonts/Unbounded-cyrillic.woff2 e30bf6a6063b6a47232bbd657e24c7cf4fdaf76fc2c50d92d9ee63e2ad2087cf || echo "tg-wrapped: Unbounded-cyrillic.woff2 not downloaded"
  get assets/fonts/Unbounded-latin.woff2 22f9b928aa3928a896340422b54d690fbb5875c30eae4c106f029c61f2289fd6 || echo "tg-wrapped: Unbounded-latin.woff2 not downloaded"
fi

cat > "$HOME/.local/bin/tg-wrapped" <<'TG_WRAPPED_HELPER'
#!/bin/sh
exec python3 "$HOME/.harness/plugins/tg-wrapped/scripts/wrapped.py" "$@"
TG_WRAPPED_HELPER
chmod +x "$HOME/.local/bin/tg-wrapped"
echo "tg-wrapped $("$HOME/.local/bin/tg-wrapped" --version) ready"
