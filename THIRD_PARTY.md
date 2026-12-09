# Third-party notices

The [MIT License](LICENSE) covers BeeHiveTeam’s original code and documentation. The following table identifies the upstream materials and the copies of their notices included with this distribution.

| Upstream | Use in this project | License and source |
| --- | --- | --- |
| OpenRGB contributors | The detector registry in `deploy/OpenRGB-1.1.json` and the motherboard identifiers in `hardware_catalog.json` are based on release 1.1. The optional SDK service runs a separately downloaded OpenRGB executable. | [Bundled upstream GPL text](LICENSES/OpenRGB-GPL-2.0.txt) · [OpenRGB source at the pinned revision](https://github.com/CalcProgrammer1/OpenRGB/tree/8e16de27858cf2be6af54a33ce003df74cb9fd3e) |
| liquidctl contributors | The USB cooler identifiers and model names in `hardware_catalog.json` are derived from the driver registrations in liquidctl 1.16.0. | [Bundled upstream GPL text](LICENSES/liquidctl-GPL-3.0.txt) · [liquidctl 1.16.0](https://github.com/liquidctl/liquidctl/tree/v1.16.0) |
| Polylux contributors | Ryujin II LCD protocol reference for the settings report and built-in animation selection. | [Upstream MIT copyright and license](LICENSES/Polylux-MIT.txt) · [Ryujin LCD driver](https://github.com/vladulus/polylux/blob/2a93aba/polylux/drivers/ryujin_lcd/driver.py) |

`tools/build_hardware_catalog.py` records the source archive checksums and rebuilds the two device tables. Device descriptions and brand names are used for identification.

The hardware notes also reference AgentLCD’s Windows driver and liquidctl’s experimental display work. [AgentLCD](https://github.com/yuefdev/agent-lcd/blob/f4d9b9bee23a6e6bd8e40b8c42e08b1a73c4cf84/src/drivers/ryujin.rs) · [liquidctl display pull request](https://github.com/liquidctl/liquidctl/pull/944)
