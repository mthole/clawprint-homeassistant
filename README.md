# Clawprint for Home Assistant

See your Bambu Lab printer, AMS humidity, remaining filament and live video on the same dashboard as the rest of your home. This **read-only** integration gets its data from [Clawprint Server](https://github.com/mthole/clawprint-server). Your iPhone, browser and Home Assistant share the server’s single camera connection to the printer.

Clawprint handles the spool inventory and optional drying policy. Home Assistant can chart the readings, show the camera and react to print events. Keep your existing Bambu Lab integration for other sensors or controls. Choose one owner for each task so two systems don’t start a drying cycle, debit a spool or send the same alert.

## Install

Use Clawprint Server **0.4.0 or later** on your network. This release was tested with **Home Assistant Core 2026.12.2** and an H2C. The integration needs a route from Home Assistant to the server’s HTTPS address. You can leave printer controls disabled.

Pick one installation method.

- **Manual** — Download the [component ZIP](https://github.com/mthole/clawprint-homeassistant/releases/latest) from the release assets. Copy its `custom_components/clawprint` folder into the `custom_components` folder next to your `configuration.yaml`. Create the parent folder if necessary. You should end up with `custom_components/clawprint/manifest.json`.
- **HACS** — Add `https://github.com/mthole/clawprint-homeassistant` as a [custom repository](https://www.hacs.xyz/docs/faq/custom_repositories/), select **Integration**, then download Clawprint.

Restart Home Assistant Core after copying the files. To update manually, replace just the `clawprint` directory with the new version and restart Core. Your connection is stored in the config entry.

## Connect

1. In your Clawprint Server folder, run `./clawprint homeassistant home`. Give each Home Assistant installation a distinct name.
2. In Home Assistant open **Settings → Devices & services → Add integration → Clawprint**. Paste the complete code starting with `clawprint:ha1:`.
3. Open the new device. Compare the print phase and one spool with the Clawprint dashboard. Open **Live camera** and check for motion before replacing an existing camera card.

Treat the code as a password. It grants access to printer status and video until revoked. Home Assistant saves the code in its configuration, so protect your backups. The built-in HTTPS setup pins the server certificate from this code. The integration never needs your printer LAN code, an iPhone pairing or a push account.

## Example dashboard

Add a manual card in the dashboard editor. Adjust entity IDs to match the device page, especially if you have several servers.

```yaml
type: vertical-stack
cards:
  - type: picture-entity
    entity: camera.clawprint_live
    camera_view: live
    show_state: false
    show_name: false
  - type: entities
    entities:
      - sensor.clawprint_phase
      - sensor.clawprint_progress
      - binary_sensor.clawprint_shortage
      - sensor.clawprint_filament
  - type: history-graph
    title: AMS humidity
    hours_to_show: 24
    entities:
      - sensor.clawprint_ams_0_humidity
  - type: history-graph
    title: AMS temperature
    hours_to_show: 24
    entities:
      - sensor.clawprint_ams_0_temperature
      - sensor.clawprint_ams_0_target
```

### Reading the entities

| Area | What you get |
| --- | --- |
| Printer | Connectivity, phase, progress and whether a finished print was collected. Collection is inferred when a closed door opens after completion. |
| Each AMS | Humidity, measured temperature, drying target, time remaining and whether a cycle is running. Home Assistant displays temperatures in your configured units. |
| Each bay | Percentage, estimated grams, material, color, active status and source. For example, `sensor.clawprint_spool_0_2` is the third bay of unit 0. A missing estimate stays unknown. |
| Filament check | `sensor.clawprint_supply` has a per-bay breakdown. The problem sensor turns on for a predicted shortage. Unknown means there isn’t enough verified information to decide. The comparison uses the original slice, not a running weight measurement. |
| Events | `event.clawprint_print` reports the latest new event, including `filament_shortage`, `filament_runout`, `paused`, `resumed` and `finished`. A prediction is separate from a printer-reported runout. |
| Camera | Live video and still images through the existing shared feed. The player may take a few seconds to buffer even with a warm server. |

Status refreshes every 15 seconds. Existing events become the baseline when you connect or recover after a gap. This prevents a restart from replaying old alerts. A disconnected printer and a server that cannot be reached appear separately. If Clawprint loses the printer, its connectivity entity turns off. If Home Assistant loses Clawprint, the entities become unavailable.

## Recovery and removal

- **Can’t connect** — Check that the server is up and reachable from the HA host. In the Clawprint folder run `./clawprint doctor --camera`. Check the HTTPS address and local firewall.
- **Already configured** — Open the existing entry and select **Reconfigure**. For a rotated certificate or revoked account, issue a new code with a different name on the same server. Reconfiguring cannot move your sensors to a different server.
- **No camera** — Verify Liveview access on the printer. Test video in a browser on the same network. Close any old direct views that still connect to the printer.
- **Remove access** — Run `./clawprint viewers` to identify the viewer, then `./clawprint viewers revoke ha-home` for the example above. Remove the entry from Home Assistant. Removing the entry alone leaves the server credential valid.

## Development

Use Python 3.14 in an isolated environment. The tests use a temporary Core instance with a simulated printer. To include the optional Docker test, set `CLAWPRINT_SERVER_SOURCE` to a checked-out [server release](https://github.com/mthole/clawprint-server) with the matching local Linux image and choose an unused test subnet.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
ruff check .
ruff format --check .
python -m pytest -q
```

Please omit viewer codes, backups, private addresses, filenames and camera images from issue reports. See the [MIT license](LICENSE).
