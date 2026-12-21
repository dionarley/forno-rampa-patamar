#!/usr/bin/env sh
# Instala o atalho (entrada .desktop), o ícone e o lançador do app no perfil do usuário.
# Uso: ./packaging/install-desktop.sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_DIR="$HOME/.local/bin"
ICON_NAME="forno-rampa-patamar"
ASSETS="$ROOT/forno_app/assets"
WRAPPER="$BIN_DIR/$ICON_NAME"

if [ ! -x "$ROOT/.venv/bin/forno-app" ]; then
    echo "Ambiente .venv não encontrado. Rode 'uv sync' em $ROOT antes." >&2
    exit 1
fi

mkdir -p "$BIN_DIR" "$DATA_HOME/applications"

# Lançador: usa o ambiente do projeto e, se existir, a biblioteca GL do sistema
# de empacotamento do usuário (NixOS sem libGL global).
cat > "$WRAPPER" <<EOF
#!/bin/sh
# Gerado por packaging/install-desktop.sh — executa o forno-rampa-patamar.
APP_DIR='$ROOT'
if [ -z "\${QT_QPA_PLATFORM:-}" ] && [ -n "\${WAYLAND_DISPLAY:-}" ]; then
    export QT_QPA_PLATFORM=wayland
fi
GL_FALLBACK="\${HOME}/.local/share/voxwerk/umgebung/lib"
if [ -d "\$GL_FALLBACK" ] && [ -z "\${LD_LIBRARY_PATH:-}" ]; then
    export LD_LIBRARY_PATH="\$GL_FALLBACK"
elif [ -d "\$GL_FALLBACK" ]; then
    export LD_LIBRARY_PATH="\$LD_LIBRARY_PATH:\$GL_FALLBACK"
fi
exec "\$APP_DIR/.venv/bin/forno-app" "\$@"
EOF
chmod +x "$WRAPPER"

# Ícones no tema hicolor (Umbriel/Wayland resolve pelo nome do ícone no .desktop).
for size in 32 48 64 128 256 512; do
    src="$ASSETS/$ICON_NAME-$size.png"
    [ -f "$src" ] || continue
    if [ "$size" -eq 512 ]; then
        dir="$DATA_HOME/icons/hicolor/512x512/apps"
    else
        dir="$DATA_HOME/icons/hicolor/${size}x${size}/apps"
    fi
    mkdir -p "$dir"
    cp -f "$src" "$dir/$ICON_NAME.png"
done

# Entrada .desktop com Exec absoluto (funciona mesmo sem ~/.local/bin no PATH).
DESKTOP="$DATA_HOME/applications/$ICON_NAME.desktop"
cp -f "$ROOT/packaging/$ICON_NAME.desktop" "$DESKTOP"
sed -i "s|^Exec=.*|Exec=$WRAPPER|" "$DESKTOP"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Instalado:"
echo "  lançador: $WRAPPER"
echo "  atalho:   $DESKTOP"
echo "  ícones:   $DATA_HOME/icons/hicolor/*/apps/$ICON_NAME.png"
