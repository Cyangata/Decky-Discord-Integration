# Decky Discord Integration (v1.0.0)

Plugin para **Decky Loader** compatible con **SteamOS** y **Bazzite**, diseñado para integrar **Discord (Flatpak)** en Modo Juego de forma limpia, invisible, segura y 100% adaptable a mando — sin necesidad de terminal, Flatseal ni crear aplicaciones en el portal de desarrolladores.

## Características v1.0.0

1. **Discord (Flatpak) en segundo plano completamente invisible**
   - Detecta instalaciones Flatpak desde **Discover** (SteamOS) o **Bazaar** (Bazzite), tanto de usuario como de sistema (`com.discordapp.Discord`, `PTB`, `Canary`).
   - Ejecuta Discord dentro de un compositor virtual aislado (`gamescope --backend headless` → `Xvfb` → `Xwayland`) para garantizar que **nunca aparezca ninguna ventana de Discord** en Modo Juego.
   - **Handoff automático a Modo Escritorio:** al pasar a KDE Plasma o GNOME, cierra únicamente la instancia invisible del plugin para que puedas gestionar Discord normalmente desde tu escritorio, manteniendo Rich Presence activo.
   - **Resiliencia para consolas/HTPC:** soporta arranque rápido con lanzamiento inmediato de juegos, cortes de internet con recuperación automática, suspensión/reanudación (`S3`/`s2idle`) y sesiones prolongadas.

2. **Pestaña dedicada de Discord en el QAM y controles rápidos locales**
   - Añade su propia casilla con el ícono de Discord en la barra lateral del **Quick Access Menu (QAM)** (activable/desactivable desde el panel).
   - Botones rápidos de **estado local** para mando: **Activo**, **No molestar** (pausa avisos en Steam), **Ocultar juego** (pausa Rich Presence) y **Desconectar** (cierra Discord en segundo plano y libera RAM).

3. **Discord Rich Presence inteligente por distro o dispositivo**
   - Reporta tu juego actual usando `status_display_type: 2` (`DETAILS`) para que tus amigos vean:
     - `"Jugando Fields of Mistria en Bazzite"` (detección automática de distro: Bazzite, SteamOS, etc.)
     - `"Jugando Fields of Mistria en Steam Deck"`
     - `"Jugando Fields of Mistria en Steam Machine"`
     - `"Jugando Fields of Mistria en HTPC"`
     - `"Jugando Fields of Mistria"` (solo título del juego)
   - Reporta la **carátula oficial del juego** (Steam CDN + API de Steam Store + soporte opcional de SteamGridDB) y el **ícono monocromático** de la distro o dispositivo (`assets/icons/`).
   - Funciona **out-of-the-box sin Client ID** gracias al catálogo oficial de Discord (`/api/v10/applications/detectable`), manteniendo Client ID personalizado como opción secundaria reversible.

4. **Notificaciones de Discord en Modo Juego (Silenciosas y No Interactivas)**
   - Arquitectura D-Bus dual en Python puro (`org.freedesktop.Notifications` + `org.kde.StatusNotifierWatcher` con `DO_NOT_QUEUE`, más canal paralelo `BecomeMonitor` para `Notify` y `org.freedesktop.portal.Notification.AddNotification`).
   - Muestra notificaciones nativas de Steam (`playSound: false`, `onClick` desactivado para nunca abrir Discord), truncadas de forma segura para no romper la interfaz.
   - Silencia los sonidos propios de Discord en PipeWire/PulseAudio (`wpctl` / `pactl`) mientras juegas.
   - **Detección de llamadas entrantes:** identifica llamadas privadas o grupales y muestra un aviso claro indicando que no se puede contestar en Modo Juego y que revises tu móvil o Modo Escritorio.

5. **Preparado para Discord Phoenix y Roadmap v1.1.0**
   - Sin inyección de código ni modificación del cliente de Discord (100% compatible con los ToS y preparado para **Discord Phoenix**). Consulta [docs/FEASIBILITY_AND_PHOENIX.md](docs/FEASIBILITY_AND_PHOENIX.md).
   - **Próximamente en v1.1.0:** canales de voz (unirse, silenciar micrófono, silenciar audio, Krisp), gestión de llamadas y actualizador integrado.

## Requisitos previos

1. Instalar **Discord (Flatpak)** desde **Discover** (SteamOS) o **Bazaar** (Bazzite).
2. Abrir Discord una sola vez en **Modo Escritorio** e iniciar sesión.
3. **¡Listo!** No necesitas abrir la terminal ni configurar ningún Client ID.
   - *(Opcional / secundario)* Puedes activar, editar o borrar un **Discord Application Client ID** propio desde *Ajustes avanzados*.

## Licencia

Distribuido bajo licencia **MIT** (consulta [LICENSE](LICENSE)).

*Aviso de marcas registradas:* Discord es una marca registrada de Discord Inc. Steam, SteamOS, Steam Deck y Steam Machine son marcas registradas de Valve Corporation. Este es un proyecto comunitario independiente de código abierto sin afiliación oficial con dichas compañías.

## Instalación desde ZIP (Decky Loader)

1. En Steam Modo Juego, abre el QAM → **Decky** → **Ajustes (engranaje)** → **General** → activa **Developer Mode**.
2. En la pestaña **Developer**, elige **Install Plugin from ZIP** y selecciona `DeckyDiscordIntegration-v1.0.0.zip`.

## Desarrollo y Pruebas

```bash
# Pruebas completas del backend (Python stdlib unittest)
npm run test:backend

# Validación de tipos TypeScript y compilación de bundle Decky
npm run typecheck
npm run build

# Empaquetar ZIP instalable para Decky Loader
npm run package
```
