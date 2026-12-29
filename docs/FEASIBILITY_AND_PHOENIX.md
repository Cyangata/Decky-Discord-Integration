# Estudio de Viabilidad y Análisis Futuro: Discord Phoenix

## 1. Resumen Ejecutivo de Viabilidad (SteamOS y Bazzite)

El proyecto **Decky Discord Integration** es **técnicamente viable** en SteamOS, Bazzite y CachyOS, con capas de abstracción limpias y tolerantes a fallos sin inyectar código ni requerir permisos `root`.

| Característica | Viabilidad | Solución Técnica Implementada | Limitación / Nota Realista |
| :--- | :--- | :--- | :--- |
| **Abrir Discord Flatpak invisible en Modo Juego** | **Alta** | Cadena de aislamiento gráfico sin ventana: `gamescope --backend headless` (presente por defecto en SteamOS y Bazzite) → `Xvfb` (presente en Bazzite) → `Xwayland`/fallback. Detecta `com.discordapp.Discord`, `PTB` y `Canary` instalados por Discover o Bazaar (usuario o sistema), e instala automáticamente desde Flathub (`--user`) si falta. | Requiere que el usuario haya iniciado sesión al menos una vez en Discord en Modo Escritorio (para que exista la sesión autenticada en `~/.var/app/com.discordapp.Discord`). |
| **Rich Presence: `"Ejecutando {aplicación} en {distro/equipo}"`** | **Alta** | Protocolo binario Discord Local IPC (`discord-ipc-0..9`) en Python puro usando `type: 0` (Playing) y `status_display_type`, mostrando la aplicación y la distribución o dispositivo sin duplicar el título. Suprime por defecto las aplicaciones marcadas como **Privadas** u **Ocultas** en Steam. | Usa el catálogo público oficial `/api/v10/applications/detectable` sin configuración; el Client ID propio queda solo como opción secundaria avanzada. |
| **Ícono de la aplicación + Ícono de distro/máquina** | **Alta** | `large_image`: URL directa del CDN oficial de Steam (`shared.fastly.steamstatic.com`) para aplicaciones de Steam, y búsqueda pública en catálogo de Discord / Steam Store (sin API key) o SteamGridDB opcional para aplicaciones ajenas a Steam. `small_image`: íconos monocromáticos PNG de 8 bits (512×512) de Steam Deck, Steam Machine, HTPC, Bazzite, SteamOS y Linux. | **Restricción de Discord**: el proxy multimedia de Discord NO acepta archivos locales (`file://`) ni SVG crudos; solo acepta claves de Asset subidas al Developer Portal o URLs públicas HTTPS (PNG/JPG/WebP). |
| **Notificaciones silenciosas en Modo Juego (sin interactuar con Discord)** | **Alta** | Demonio D-Bus puro en Python (`org.freedesktop.Notifications` con `DO_NOT_QUEUE` para no chocar con KDE/GNOME en Escritorio) + fallback pasivo `BecomeMonitor`. Reenvía solo notificaciones de Discord al frontend vía `decky.emit` → `toaster.toast({ playSound: false })` sin acción interactiva. Bloquea el audio de Discord en Modo Juego a nivel de sandbox Flatpak sin tocar Modo Escritorio. | En juegos/sesiones donde Flatpak bloquee el bus de notificaciones, el lanzador pasa únicamente `--talk-name=org.freedesktop.Notifications` y `--talk-name=org.kde.StatusNotifierWatcher`. |
| **Integración en el QAM de Decky** | **Alta** | Panel nativo en `@decky/ui` con variables CSS del tema (compatible con CSS Loader), controles locales de modo, avatar/usuario con Modo Streamer y opciones avanzadas ocultas. *(La pestaña raíz inyectada en el QAM fue deprecada en v1.3.0-rc.1 debido a limitaciones del `TabsHook` interno de Decky/Steam).* | Totalmente estable frente a actualizaciones de SteamOS y Decky Loader. |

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

5. **Canales de Voz y Llamadas (Descartado por ToS / Seguridad)**
   - Discord no ofrece una API local abierta y conforme a sus Términos de Servicio para unirse a canales de voz o contestar llamadas sin OAuth2 interactivo o inyección de cliente. Por ello, el plugin se enfoca en notificar llamadas entrantes de forma silenciosa para que el usuario responda desde su teléfono o Modo Escritorio.

---

## 3. Compatibilidad Garantizada: SteamOS vs Bazzite

| Aspecto | SteamOS (Arch inmutable) | Bazzite (Fedora Atomic / Kinoite / Silverblue) | Estrategia del Plugin |
| :--- | :--- | :--- | :--- |
| **Tienda Flatpak** | Discover (`--user` o `--system`) | Bazaar / Discover (`--user` o `--system`) | Consulta `flatpak list --app --columns=application,installation` soportando instalaciones de usuario y sistema. |
| **Compositor Headless** | `gamescope` preinstalado (sin `Xvfb` por defecto) | `gamescope` y `Xvfb` disponibles | Prioriza `gamescope --backend headless` (universal) y hace fallback automático a `Xvfb` y `Xwayland`. |
| **Versión de Python** | Python 3.11 / 3.12 / 3.13 | Python 3.12 / 3.13 / 3.14+ | **Cero dependencias externas compiladas en C** (100% biblioteca estándar de Python en el backend). |
| **Audio** | PipeWire + `wpctl` / `pactl` | PipeWire + `wpctl` / `pactl` | Detecta automáticamente `wpctl` o `pactl` para silenciar sonidos de notificación sin tocar voz activa. |
| **Detección de Distro** | `/etc/os-release` → `ID=steamos` | `/etc/os-release` → `ID=bazzite` | Normaliza nombres limpios (`SteamOS`, `Bazzite`) y detecta hardware Valve (`Jupiter`/`Galileo` → Steam Deck) vía DMI. |
