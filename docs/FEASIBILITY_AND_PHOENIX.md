# Estudio de Viabilidad y Análisis Futuro: Discord Phoenix

## 1. Resumen Ejecutivo de Viabilidad (SteamOS y Bazzite)

El proyecto **Decky Discord Integration** es **técnicamente viable** en SteamOS y Bazzite para la versión **1.0.0**, con matices arquitectónicos importantes que se resuelven mediante capas de abstracción limpias y tolerantes a fallos.

| Característica | Viabilidad v1.0.0 | Solución Técnica Implementada | Limitación / Nota Realista |
| :--- | :--- | :--- | :--- |
| **Abrir Discord Flatpak invisible en Modo Juego** | **Alta** | Cadena de aislamiento gráfico sin ventana: `gamescope --backend headless` (presente por defecto en SteamOS y Bazzite) → `Xvfb` (presente en Bazzite) → `Xwayland`/fallback. Detecta `com.discordapp.Discord`, `PTB` y `Canary` instalados por Discover o Bazaar (usuario o sistema). | Requiere que el usuario haya iniciado sesión al menos una vez en Discord en Modo Escritorio (para que exista la sesión autenticada en `~/.var/app/com.discordapp.Discord`). |
| **Rich Presence: `"Jugando {juego} en {distro/equipo}"`** | **Alta** | Protocolo binario Discord Local IPC (`discord-ipc-0..9`) en Python puro usando `type: 0` (Playing) y **`status_display_type: 2` (`DETAILS`)**, que promueve el campo `details` al texto principal visible para otros usuarios (ej. `"Jugando a Fields of Mistria en Bazzite"` o `"Jugando a Fields of Mistria"`). | Discord exige un `client_id` válido del Developer Portal para emitir Rich Presence por IPC local. Se incluye un campo configurable y guía paso a paso (1 minuto) para usar el ID del proyecto o uno propio. |
| **Ícono del juego + Ícono de distro/máquina** | **Alta** | `large_image`: URL directa del CDN oficial de Steam (`shared.fastly.steamstatic.com`) para juegos de Steam, con fallback opcional a SteamGridDB/ícono genérico para juegos No-Steam. `small_image`: íconos monocromáticos PNG (512×512) de Steam Deck, Steam Machine, HTPC, Bazzite y SteamOS. | **Restricción de Discord**: el proxy multimedia de Discord NO acepta archivos locales (`file://`) ni SVG crudos; solo acepta claves de Asset subidas al Developer Portal o URLs públicas HTTPS (PNG/JPG/WebP). El plugin soporta ambos modos. |
| **Notificaciones silenciosas en Modo Juego (sin interactuar con Discord)** | **Alta** | Demonio D-Bus puro en Python (`org.freedesktop.Notifications` con `DO_NOT_QUEUE` para no chocar con KDE/GNOME en Escritorio) + fallback pasivo `dbus-monitor`. Reenvía solo notificaciones de Discord al frontend vía `decky.emit` → `toaster.toast({ playSound: false })` sin acción interactiva. Silencia además el flujo de audio de notificaciones de Discord en PipeWire/PulseAudio (`wpctl`/`pactl`) mientras no haya llamada de voz activa. | En juegos/sesiones donde Flatpak bloquee el bus de notificaciones, basta permitir `org.freedesktop.Notifications` (comportamiento estándar del Flatpak oficial de Flathub). |
| **Casilla / Categoría propia en el QAM** | **Media-Alta (con fallback seguro)** | Decky provee una vista dedicada por plugin dentro de la pestaña de Decky. Adicionalmente, el plugin incluye un modo opcional y no destructivo de **Pestaña Propia en QAM** que intenta inyectar una casilla dedicada de Discord en el QAM de Steam, con degradación elegante si Valve cambia la estructura interna del cliente (y total compatibilidad con el plugin *Quick Tab*). | Valve no expone una API pública estable para añadir pestañas raíz en el QAM; por ello el inyector es defensivo, opcional y nunca puede romper el plugin ni Steam UI. |
| **Canales de voz + Mute + Deafen + Krisp (TBA v1.1.0)** | **Media (Preparado en arquitectura)** | Interfaz desacoplada `VoiceControllerInterface` preparada para Discord Local RPC (`AUTHENTICATE`, `GET_GUILDS`, `GET_CHANNELS`, `SELECT_VOICE_CHANNEL`, `SET_VOICE_SETTINGS`) + respaldo de control de audio por PipeWire. | Los scopes RPC de voz (`rpc`, `rpc.voice.read`, `rpc.voice.write`) requieren autorización OAuth2 local (una ventana de consentimiento en Modo Escritorio) o integración con Discord Social SDK. **Krisp** no siempre está expuesto directamente vía `SET_VOICE_SETTINGS` en todas las versiones del RPC local; puede requerir gestión híbrida o el nuevo SDK en v1.1.0. |

---

## 2. Impacto Futuro: Actualización **Discord Phoenix** (Rust + GPUI)

**Discord Phoenix** es la reescritura nativa desde cero del cliente de escritorio de Discord usando **Rust y GPUI**, reemplazando Electron/Chromium (con reducciones drásticas de RAM y tiempo de arranque ~90% más rápido). Ya existe acceso anticipado en Linux/Windows/macOS y se desplegará gratuitamente a todos los usuarios.

### ¿Cómo alterará Discord Phoenix a este proyecto?

1. **Consumo de recursos en segundo plano (Gran beneficio)**
   - El cliente Electron actual consume entre 350 MB y 800 MB de RAM en reposo.
   - **Discord Phoenix** reduce radicalmente la huella de memoria y CPU, haciendo que mantener Discord en segundo plano en Steam Deck (16 GB compartidos VRAM+RAM) sea muchísimo más viable y menos costoso para el rendimiento de los juegos.

2. **Motor gráfico: adiós Electron/Ozone, hola GPUI + Wayland nativo (Riesgo Alto si no se prevé)**
   - Flags específicos de Chromium/Electron como `--enable-features=UseOzonePlatform`, `--ozone-platform=...` o incluso `--start-minimized` podrían cambiar o ser ignorados por el binario Rust/GPUI.
   - **Cómo queda preparado nuestro plugin en v1.0.0**:
     - El lanzador invisible **no depende de `--start-minimized`** para ocultar ventanas: aísla el proceso completo dentro de un servidor gráfico virtual (`gamescope --backend headless` o `Xvfb`). Incluso si Phoenix ignora `--start-minimized` y abre su ventana principal a pantalla completa, esa ventana vive dentro del compositor virtual headless y **jamás aparece en la pantalla del usuario en Modo Juego**.
     - El lanzador soporta un modo de compatibilidad Wayland/X11 configurable (`auto`, `x11-isolated`, `wayland-isolated`) dentro de `gamescope --backend headless`, que expone tanto Wayland como XWayland virtuales.

3. **Rutas de sockets IPC (`discord-ipc-0`) y protocolos RPC (Riesgo Medio-Alto)**
   - En builds tempranas de Phoenix en Linux, el socket IPC puede exponerse en `$XDG_RUNTIME_DIR/discord-ipc-0` en lugar de (o además de) `$XDG_RUNTIME_DIR/app/com.discordapp.Discord/discord-ipc-0`, o usar un nombre/ruta nueva si cambia el paquete Flatpak o el puente de sandbox.
   - **Cómo queda preparado nuestro plugin en v1.0.0**:
     - Descubrimiento multi-ruta priorizado (`app/com.discordapp.Discord*`, `$XDG_RUNTIME_DIR/discord-ipc-*`, `/tmp/discord-ipc-*`, `snap.discord`, y ruta personalizada configurable por el usuario).
     - Detección heurística del cliente en ejecución (`electron` vs `phoenix`) inspeccionando el proceso y entorno para ajustar flags y rutas automáticamente.
     - Capa de transporte desacoplada (`IPCTransport`) lista para soportar en el futuro el protocolo IPC actualizado o Discord Social SDK sin reescribir la lógica de Presence ni la UI.

4. **Notificaciones de escritorio (`org.freedesktop.Notifications` vs `org.freedesktop.portal.Notification`) (Riesgo Medio)**
   - Un cliente nativo en Rust/GPUI en Flatpak tiende a preferir los **XDG Desktop Portals** (`org.freedesktop.portal.Notification`) o `ashpd`/`notify-rust` sobre `org.freedesktop.Notifications`.
   - Además, el `app_name` enviado por D-Bus puede variar (`Discord`, `discord`, `Discord Phoenix`, `com.discordapp.Discord`).
   - **Cómo queda preparado nuestro plugin en v1.0.0**:
     - Nuestro interceptor D-Bus escucha tanto `org.freedesktop.Notifications.Notify` como el fallback pasivo para `org.freedesktop.portal.Notification.AddNotification`.
     - El filtro de coincidencia de origen acepta variantes (`discord`, `phoenix`, `com.discordapp.discord*`) y `desktop-entry` en hints D-Bus.

5. **Control de Voz y Krisp en v1.1.0 (Riesgo Medio)**
   - Phoenix reescribe la interfaz y posiblemente las capas internas de audio/Krisp en Linux.
   - Mantener los controles de voz detrás de `VoiceControllerInterface` permite que en v1.1.0 el plugin utilice el backend RPC local estándar si Phoenix mantiene compatibilidad completa con `SET_VOICE_SETTINGS`, o conmutar a un adaptador Phoenix/PipeWire sin cambiar la UI del QAM.

---

## 3. Compatibilidad Garantizada: SteamOS vs Bazzite

| Aspecto | SteamOS (Arch inmutable) | Bazzite (Fedora Atomic / Kinoite / Silverblue) | Estrategia del Plugin |
| :--- | :--- | :--- | :--- |
| **Tienda Flatpak** | Discover (`--user` o `--system`) | Bazaar / Discover (`--user` o `--system`) | Consulta `flatpak list --app --columns=application,installation` soportando instalaciones de usuario y sistema. |
| **Compositor Headless** | `gamescope` preinstalado (sin `Xvfb` por defecto) | `gamescope` y `Xvfb` disponibles | Prioriza `gamescope --backend headless` (universal) y hace fallback automático a `Xvfb` y `Xwayland`. |
| **Versión de Python** | Python 3.11 / 3.12 / 3.13 | Python 3.12 / 3.13 / 3.14+ | **Cero dependencias externas compiladas en C** (100% biblioteca estándar de Python en el backend). |
| **Audio** | PipeWire + `wpctl` / `pactl` | PipeWire + `wpctl` / `pactl` | Detecta automáticamente `wpctl` o `pactl` para silenciar sonidos de notificación sin tocar voz activa. |
| **Detección de Distro** | `/etc/os-release` → `ID=steamos` | `/etc/os-release` → `ID=bazzite` | Normaliza nombres limpios (`SteamOS`, `Bazzite`) y detecta hardware Valve (`Jupiter`/`Galileo` → Steam Deck) vía DMI. |
