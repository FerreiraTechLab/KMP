#!/bin/bash

XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}

# Recover an interrupted Client update before reading files from KMP/. The
# recovery helper lives outside that directory so it remains available while
# KMP/ is atomically replaced.
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CLIENT_UPDATER="$SCRIPT_DIR/.kmp/client-updater.py"
recovery_python=$(command -v python3 2>/dev/null || command -v python 2>/dev/null || true)
if [ -f "$CLIENT_UPDATER" ] && [ -n "$recovery_python" ]; then
  if [ -f "$SCRIPT_DIR/.kmp/client-update/journal.json" ] && \
     ! "$recovery_python" "$CLIENT_UPDATER" recover "$SCRIPT_DIR"; then
    printf 'Falha ao recuperar atualização interrompida do KMP.\n' >&2
    exit 1
  fi
  if [ -f "$SCRIPT_DIR/.kmp/client-update/pending.json" ]; then
    printf 'Aplicando atualização pendente do KMP Client...\n'
    if ! "$recovery_python" "$CLIENT_UPDATER" apply "$SCRIPT_DIR"; then
      printf 'Falha ao aplicar atualização pendente do KMP.\n' >&2
      exit 1
    fi
  fi
elif [ -f "$SCRIPT_DIR/.kmp/client-update/journal.json" ] || \
     [ -f "$SCRIPT_DIR/.kmp/client-update/pending.json" ]; then
  printf 'Python indisponível para concluir a atualização do KMP.\n' >&2
  exit 1
fi

if [ -d "/opt/system/Tools/PortMaster/" ]; then
  controlfolder="/opt/system/Tools/PortMaster"
elif [ -d "/opt/tools/PortMaster/" ]; then
  controlfolder="/opt/tools/PortMaster"
elif [ -d "$XDG_DATA_HOME/PortMaster/" ]; then
  controlfolder="$XDG_DATA_HOME/PortMaster"
else
  controlfolder="/roms/ports/PortMaster"
fi

source "$controlfolder/control.txt"

[ -f "${controlfolder}/mod_${CFW_NAME}.txt" ] && source "${controlfolder}/mod_${CFW_NAME}.txt"

get_controls

GAMEDIR=/$directory/ports/KMP
CONFDIR="$GAMEDIR/conf/"

mkdir -p "$GAMEDIR/conf" "$GAMEDIR/conf/.portfolder" "$HOME/.portfolder"
cd "$GAMEDIR"

> "$GAMEDIR/log.txt" && exec > >(tee "$GAMEDIR/log.txt") 2>&1
KMP_VERSION="$(cat "$GAMEDIR/version.txt" 2>/dev/null || printf 'desconhecida')"
printf 'KDownloader PM v%s\n' "$KMP_VERSION"

# Show a fatal problem on screen as well as in log.txt. Firmware frontends
# throw the port's output away, so without this the user only sees a black
# screen and the return to the menu. pm_show_error waits for a button press;
# older PortMaster versions only have pm_message.
kmp_show_error() {
  printf '%s\n' "$1" >&2
  if type pm_show_error >/dev/null 2>&1; then
    pm_show_error "$1"
  elif type pm_message >/dev/null 2>&1; then
    pm_message "$1"
    sleep 10
  fi
}

kmp_fail() {
  kmp_show_error "$1"
  type pm_finish >/dev/null 2>&1 && pm_finish
  exit 1
}

# The interface runs on the LÖVE 11.5 runtime that ships inside PortMaster.
# Older PortMaster installs (common on AmberELEC) lack it. Stop early, before
# starting the daemon.
love_runtime="$controlfolder/runtimes/love_11.5/love.txt"
if [ ! -f "$love_runtime" ]; then
  kmp_fail "O KMP precisa do LÖVE 11.5, que vem com o PortMaster atual, e ele não foi encontrado em $controlfolder/runtimes. Abra o PortMaster e aceite a atualização, ou instale a versão nova de portmaster.games, e abra o KMP de novo."
fi
if [ ! -f "$GAMEDIR/game.love" ]; then
  kmp_fail "A interface do KMP (game.love) não foi encontrada em $GAMEDIR. Copie de novo a pasta KMP/ do ZIP para o lugar indicado em kpm-ferreiratechlab.web.app/docs/client/installation e abra o KMP de novo."
fi

# Set the XDG environment variables for config & savefiles
export XDG_DATA_HOME="$CONFDIR"

# libs.aarch64 also carries libtheoradec.so.1 for the LÖVE runtime: firmwares with
# libtheora 1.2, such as AmberELEC since 2026-09, only ship libtheoradec.so.2.
export LD_LIBRARY_PATH="$GAMEDIR/libs.${DEVICE_ARCH}:$LD_LIBRARY_PATH"
export SDL_GAMECONTROLLERCONFIG="$sdl_controllerconfig"
export KMP_INSTALLER="$GAMEDIR/install.py"
export KMP_CATALOG_SYNC="$GAMEDIR/catalog_sync.py"
export KMP_CATALOG_SECURITY="$GAMEDIR/catalog_security.py"
export KMP_DIAGNOSTIC="$GAMEDIR/diagnostic.py"
export KMP_SELF_UPDATE="$GAMEDIR/self_update.py"
export KMP_CLIENT_BASE="$SCRIPT_DIR"
export KMP_GAME_DIR="$GAMEDIR"
export KMP_CONF_DIR="$CONFDIR"
export KMP_DIAGNOSTIC_OUTPUT="$GAMEDIR/diagnostics"

runtime_arch=${DEVICE_ARCH:-$(uname -m)}
[ "$runtime_arch" = "arm64" ] && runtime_arch=aarch64
export KMP_DEVICE_ARCH="$runtime_arch"
firmware_name=$(printf '%s' "${CFW_NAME:-unknown}" | tr '[:upper:]' '[:lower:]')
case "$firmware_name" in
  *darkos*) firmware_name=darkos ;;
  *rocknix*) firmware_name=rocknix ;;
  *aurknix*) firmware_name=aurknix ;;
  *) firmware_name=$(printf '%s' "$firmware_name" | tr -cs 'a-z0-9_-' '_') ;;
esac
export KMP_FIRMWARE="${firmware_name%_}"
export KMP_RAM_MB="$(awk '/^MemTotal:/ {print int($2 / 1024); exit}' /proc/meminfo 2>/dev/null)"
export KMP_ANALOG_STICKS="${KMP_ANALOG_STICKS:-2}"
export KMP_RENDERERS="${KMP_RENDERERS:-gles2,opengl}"
runtime_list=""
if [ -d "$controlfolder/runtimes" ]; then
  for runtime_path in "$controlfolder"/runtimes/*; do
    [ -d "$runtime_path" ] || continue
    runtime_name=$(printf '%s' "${runtime_path##*/}" | tr '.-' '__')
    runtime_list="${runtime_list}${runtime_list:+,}${runtime_name}"
  done
fi
export KMP_RUNTIMES="$runtime_list"

if command -v python3 >/dev/null 2>&1; then
  export KMP_PYTHON="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  export KMP_PYTHON="$(command -v python)"
else
  export KMP_PYTHON=""
  printf 'Python 3 não encontrado; catálogo e instalação indisponíveis.\n' >&2
fi

# Where ports are installed. KMP itself lives in /$directory/ports/KMP, so /$directory is the
# card PortMaster uses on this firmware. muOS lists launchers from <card>/ROMS/Ports and keeps
# the data in <card>/ports; the other firmwares keep both in <card>/ports.
ports_card="/${directory#/}"
muos_layout=0
if [ "$KMP_FIRMWARE" = "muos" ] || [ -d /opt/muos ]; then muos_layout=1; fi
case "$ports_card" in
  /roms|/roms2) port_cards="/roms /roms2" ;;
  /mnt/mmc|/mnt/sdcard) port_cards="/mnt/mmc /mnt/sdcard" ;;
  *) port_cards="$ports_card" ;;
esac
target_index=0
for card in $port_cards; do
  if [ "$card" != "$ports_card" ] && [ "$muos_layout" = "1" ] && \
     ! awk -v m="$card" '$2 == m {found=1} END {exit !found}' /proc/mounts; then
    continue   # cartão 2 do muOS não inserido: não criar pastas no sistema
  fi
  target_index=$((target_index + 1))
  launchers="$card/ports"
  if [ "$muos_layout" = "1" ]; then
    launchers="$card/ROMS/Ports"
    mkdir -p "$card/ports" "$launchers" 2>/dev/null || true
  fi
  case "$card" in /roms2|/mnt/sdcard) label="SD2 ($card)" ;; *) label="SD1 ($card)" ;; esac
  export "KMP_PORTS_$target_index=$card/ports"
  export "KMP_LAUNCHERS_$target_index=$launchers"
  export "KMP_PORTS_LABEL_$target_index=$label"
done
# O 0.2.62 instalava em /roms/ports também no muOS; esses ports continuam na lista para
# poderem ser desinstalados.
if [ "$muos_layout" = "1" ] && [ -d /roms/ports/.kmp/manifests ]; then
  export KMP_LEGACY_PORTS=/roms/ports
fi

# Finish or roll back installations interrupted by a previous power loss.
for recovery_root in $(printf '%s\n' "${KMP_PORTS_1:-}" "${KMP_PORTS_2:-}" \
                       "${KMP_LEGACY_PORTS:-}" /roms/ports /roms2/ports | awk 'NF && !seen[$0]++'); do
  if [ -n "$KMP_PYTHON" ] && [ -d "$recovery_root" ]; then
    recovery_result=$("$KMP_PYTHON" "$KMP_INSTALLER" recover "$recovery_root") || {
      printf 'Falha ao recuperar instalações em %s\n' "$recovery_root" >&2
      continue
    }
    [ "$recovery_result" = "[]" ] || \
      printf 'Instalações recuperadas em %s: %s\n' "$recovery_root" "$recovery_result"
  fi
done
if [ -f "$GAMEDIR/catalog-sources.txt" ] && [ -f "$GAMEDIR/catalog-root.pub" ]; then
  trusted_catalog_key="$CONFDIR/catalog/trusted-key.pem"
  root_generation_file="$CONFDIR/catalog/root-generation"
  bundled_root_generation=$(cat "$GAMEDIR/catalog-root-generation" 2>/dev/null || printf '1')
  installed_root_generation=$(cat "$root_generation_file" 2>/dev/null || printf '0')
  if [ ! -s "$trusted_catalog_key" ] || [ "$installed_root_generation" != "$bundled_root_generation" ]; then
    mkdir -p "$CONFDIR/catalog"
    install -m 600 "$GAMEDIR/catalog-root.pub" "$trusted_catalog_key"
    if [ -f "$CONFDIR/catalog/state.json" ]; then
      mv -f "$CONFDIR/catalog/state.json" \
        "$CONFDIR/catalog/state.pre-root-${installed_root_generation}.json"
    fi
    rm -f "$CONFDIR/catalog/pending/head.json" "$CONFDIR/catalog/pending/head.json.sig"
    printf '%s\n' "$bundled_root_generation" > "$root_generation_file"
  fi
  export KMP_CATALOG_SOURCES="$GAMEDIR/catalog-sources.txt"
  export KMP_CATALOG_PUBLIC_KEY="$trusted_catalog_key"
  export KMP_CATALOG_STATE="$CONFDIR/catalog/state.json"
  export KMP_CATALOG_PENDING="$CONFDIR/catalog/pending"
  export KMP_CATALOG_DOWNLOADS="$CONFDIR/catalog/torrents"
  export KMP_CATALOG_ACTIVE="$CONFDIR/catalog/active.json"
fi
if [ -f "$GAMEDIR/catalog-url.txt" ]; then
  IFS= read -r KMP_CATALOG_URL < "$GAMEDIR/catalog-url.txt"
  export KMP_CATALOG_URL
elif [ -f "$GAMEDIR/demo/catalog-v1.json" ]; then
  export KMP_CATALOG_URL="file://$GAMEDIR/demo/catalog-v1.json"
fi
if [ -f "$GAMEDIR/peer.txt" ]; then
  IFS= read -r KMP_PEER < "$GAMEDIR/peer.txt"
  KMP_PEER="$(printf '%s' "$KMP_PEER" | tr -d '[:space:]')"
  export KMP_PEER
fi

# Prefer the KMP engine with BEP 55 hole punching. Keep aria2 as a migration
# fallback for packages that do not contain kmp-torrentd yet.
bundled_torrentd="$GAMEDIR/libs.${runtime_arch}/kmp-torrentd"
bundled_aria2="$GAMEDIR/libs.${runtime_arch}/aria2c"
if [ -f "$bundled_torrentd" ]; then
  chmod +x "$bundled_torrentd" 2>/dev/null || true
fi
if [ -f "$bundled_aria2" ]; then
  chmod +x "$bundled_aria2" 2>/dev/null || true
fi
if [ -x "$bundled_torrentd" ]; then
  export KMP_ARIA2="$bundled_torrentd"
elif [ -x "$bundled_aria2" ]; then
  export KMP_ARIA2="$bundled_aria2"
elif command -v aria2c >/dev/null 2>&1; then
  export KMP_ARIA2="$(command -v aria2c)"
else
  export KMP_ARIA2=""
fi

source "$love_runtime"

# The DarkOS image does not run a PipeWire user session. Set this after loading
# the runtime in case love.txt changes the audio environment.
printf '[general]\ndrivers=alsa\n' > "$CONFDIR/alsoft.conf"
export ALSOFT_CONF="$CONFDIR/alsoft.conf"
export ALSOFT_DRIVERS="alsa"

printf 'Backend BitTorrent: %s\n' "${KMP_ARIA2:-não encontrado}"
printf 'Python: %s\n' "${KMP_PYTHON:-não encontrado}"
printf 'Peer direto: %s\n' "${KMP_PEER:-não configurado}"

# Start or reuse the persistent BitTorrent daemon. It keeps completed torrents
# seeding after the graphical interface closes.
if [ -n "$KMP_ARIA2" ]; then
  if "$GAMEDIR/daemon.sh" start "$KMP_ARIA2" "$CONFDIR/daemon" "$CONFDIR/torrent" >/dev/null; then
    set -a
    source "$CONFDIR/daemon/rpc.env"
    set +a
  else
    export KMP_ARIA2_RPC=""
    export KMP_ARIA2_SECRET=""
  fi
fi

# An opted-in console mirrors approved packages with the daemon it already
# uses. Data stays under KMP/conf and therefore never appears as another port.
community_enabled=$(sed -n 's/^community_node=//p' "$CONFDIR/daemon/settings.conf" 2>/dev/null | tail -n 1)
case "$community_enabled" in 0) ;; *) community_enabled=1 ;; esac
community_limit=$(sed -n 's/^community_storage_mb=//p' "$CONFDIR/daemon/settings.conf" 2>/dev/null | tail -n 1)
case "$community_limit" in ''|*[!0-9]*) community_limit=4096 ;; esac
if [ "$community_enabled" = "1" ] && [ -n "$KMP_PYTHON" ] &&
   [ -s "$CONFDIR/catalog/active.json" ] && [ -n "${KMP_ARIA2_RPC:-}" ]; then
  "$KMP_PYTHON" "$GAMEDIR/community_node.py" \
    --catalog "$CONFDIR/catalog/active.json" \
    --directory "$CONFDIR/community/packages" \
    --rpc "$KMP_ARIA2_RPC" --secret "$KMP_ARIA2_SECRET" \
    --limit-mb "$community_limit" >> "$CONFDIR/daemon/community.log" 2>&1 || true
fi
# Warn when the console exposes SSH with the firmware's default password. The check runs in
# the background (yescrypt is slow on these CPUs) and the interface picks the result up when
# it appears. ArkOS and dArkOS run ports as `ark`, who cannot read /etc/shadow; their
# passwordless sudo lets the check read it without asking for anything.
export KMP_SSH_STATUS="$CONFDIR/security/ssh.json"
rm -f "$KMP_SSH_STATUS"
if [ -n "$KMP_PYTHON" ] && mkdir -p "$CONFDIR/security"; then
  ssh_check_sudo=""
  if [ "$(id -u)" != "0" ] && [ ! -r /etc/shadow ] && sudo -n true 2>/dev/null; then
    ssh_check_sudo="sudo -n"
  fi
  (
    $ssh_check_sudo "$KMP_PYTHON" "$GAMEDIR/ssh_check.py" \
      --cache "$CONFDIR/security/ssh-cache.json" > "$KMP_SSH_STATUS.tmp" 2>/dev/null &&
      mv -f "$KMP_SSH_STATUS.tmp" "$KMP_SSH_STATUS"
  ) &
fi

export KMP_COMMUNITY_CONTROL="$GAMEDIR/community_control.py"
export KMP_COMMUNITY_SETTINGS="$CONFDIR/daemon/settings.conf"
export KMP_COMMUNITY_DIRECTORY="$CONFDIR/community/packages"

# Run the love runtime
$GPTOKEYB "$LOVE_GPTK" &
gptokeyb_pid=$!
pm_platform_helper "$LOVE_BINARY"
love_started=$SECONDS
love_log_start=$(wc -l < "$GAMEDIR/log.txt" 2>/dev/null || printf '0')
$LOVE_RUN "$GAMEDIR/game.love"
love_status=$?
love_seconds=$((SECONDS - love_started))
printf 'Interface terminou com código %s depois de %s s.\n' "$love_status" "$love_seconds"

# A crash, a missing library or a GPU/window error ends LÖVE with an error
# code, or right after it starts. Show the reason instead of a black screen.
# Quitting from the KMP menu returns 0; the firmware's exit shortcut kills
# LÖVE with SIGKILL, SIGTERM or SIGINT (137, 143, 130), which is not an error.
love_failed=0
case "$love_status" in
  0) [ "$love_seconds" -lt 3 ] && love_failed=1 ;;
  130|137|143) ;;
  *) [ "$love_status" -le 128 ] && love_failed=1 ;;
esac
case "$love_status" in
  132|134|135|136|139) love_failed=1 ;;  # SIGILL, SIGABRT, SIGBUS, SIGFPE, SIGSEGV
esac
if [ "$love_failed" -eq 1 ]; then
  kill "$gptokeyb_pid" 2>/dev/null
  sleep 1
  # Only what LÖVE printed after it started, without the gptokeyb chatter.
  love_log_tail=$(tail -n +"$((love_log_start + 1))" "$GAMEDIR/log.txt" 2>/dev/null |
    grep -v -e '^[[:space:]]*$' -e '^\[GPTK\]' -e '^Interface terminou com código' |
    tail -n 8 | cut -c1-220)
  [ -n "$love_log_tail" ] || love_log_tail="(a interface não deixou mensagem de erro)"
  kmp_show_error "A interface do KMP fechou com erro (código $love_status, depois de $love_seconds s). Mensagens da interface:
$love_log_tail

Mande o arquivo $GAMEDIR/log.txt no relato do problema."
fi

if [ -f "$SCRIPT_DIR/.kmp/client-update/pending.json" ] && [ -f "$CLIENT_UPDATER" ]; then
  printf 'Aplicando atualização verificada do KMP Client...\n'
  if "$KMP_PYTHON" "$CLIENT_UPDATER" apply "$SCRIPT_DIR"; then
    printf 'KMP Client atualizado. A nova versão será usada na próxima abertura.\n'
  else
    printf 'Falha ao aplicar atualização do KMP; versão anterior restaurada.\n' >&2
  fi
fi

printf 'Interface encerrada; restaurando frontend.\n'
pm_finish
printf 'KDownloader PM finalizado.\n'
