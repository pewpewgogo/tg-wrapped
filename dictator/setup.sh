#!/bin/bash
# Installs tg-wrapped 0.5.4 into a Dictator VM. The plugin's setup block downloads this file,
# checks its SHA-256 and runs it. Written by tools/build_dictator_plugin.py; safe to run again.
set -eo pipefail
BASE="${TG_WRAPPED_BASE:-https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/20fab67ea827347bb841d156953086e638e2c45c/skills/tg-wrapped}"
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D/scripts" "$D/widget" "$D/assets/fonts" "$D/references" "$HOME/.local/bin"
ok() { case "$(sha256sum "$2" 2>/dev/null)" in "$1"*) ;; *) return 1;; esac; }  # sha256 or its start
get() {  # path under BASE, sha256
  ok "$2" "$D/$1" && return 0
  curl -fsSL --max-time 90 "$BASE/$1" -o "$D/$1.new" && ok "$2" "$D/$1.new" && mv "$D/$1.new" "$D/$1"
}

get scripts/wrapped.py 243879d811eeae87fe9a249f737c94b3e799e8a0165a5121a711e04470c38b1b || { echo "tg-wrapped: could not download wrapped.py"; exit 1; }
get references/collect.md addbf8f4739c24594bbe7c400c7ae20cb847f78b7a42a2088311fe217e14d366 || { echo "tg-wrapped: could not download collect.md"; exit 1; }
get widget/recap.loom 48204b9054ea6dab9a9108aeaf6cd8da0b02ec693b7d3db4dae9f048a1344360 || { echo "tg-wrapped: could not download the widget"; exit 1; }

# Fonts are optional: without them the card still renders, in a system font.
if [ -z "${TG_WRAPPED_OFFLINE:-}" ]; then
  get assets/fonts/MartianMono-cyrillic.woff2 2d30189f145a92ec118dc73194c7d813f218db9ec084444f6c071d419ce6b529 || echo "tg-wrapped: MartianMono-cyrillic.woff2 not downloaded"
  get assets/fonts/MartianMono-latin.woff2 d0be3a78a854bcea53a9dc26b6620ba322eaa515ccbd92bb4b6ec20a3c91b291 || echo "tg-wrapped: MartianMono-latin.woff2 not downloaded"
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
# The recap's share buttons run this, not the agent: Telegram's Loom hands a widget's emit("request") to
# ~/widgets/<name>/handler. Dictator keeps handlers as startup files and undoes one changed in a turn that read
# others' text, so it is written here, by the install the user allowed, with this home's path in it.
mkdir -p "$HOME/widgets/tg-recap"
cat > "$HOME/widgets/tg-recap/handler" <<TG_WRAPPED_HANDLER
#!/bin/sh
exec python3 "$D/scripts/wrapped.py" tap "\$1"
TG_WRAPPED_HANDLER
chmod +x "$HOME/widgets/tg-recap/handler"
echo "tg-wrapped $("$HOME/.local/bin/tg-wrapped" --version) ready"
