## Ryujin Linux Panel for Ubuntu 24.04

Try the panel without hardware by opening **ryujin-demo.html** in a browser. The demo uses simulated sensors and controls and works offline.

- Compare CPU peaks with coolant temperature, RPM, PWM and process activity over 24 hours.
- Inspect lighting zones with the local OpenRGB SDK and switch the supported Ryujin II LCD off or restore its stock animation with the optional helper.
- Switch between English and Russian.

Verify the DEB against **SHA256SUMS** before installing. Start `ryujin-panel` as a regular user and open http://127.0.0.1:18765 on the same host. Installation does not start a service. Cooling monitoring is read-only by default. Manual PWM is experimental and has only been tested with simulated writes. See the [installation and safety guide](https://github.com/BeeHiveTeam/ryujin-linux-panel/blob/v0.1.0-beta/README.md).

## Панель Ryujin для Ubuntu 24.04

Откройте **ryujin-demo.html** в браузере, чтобы попробовать панель без оборудования. Демо имитирует показания и команды и работает без сети.

- Сопоставляйте пики CPU с температурой жидкости, оборотами, PWM и нагрузкой процессов за сутки.
- Управляйте зонами OpenRGB через локальный SDK. Дополнительная служба позволяет выключить LCD поддерживаемой модели Ryujin II и вернуть стандартную заставку.
- Переключайтесь между русским и английским языками.

Перед установкой сверьте контрольную сумму DEB с **SHA256SUMS**. Запустите `ryujin-panel` от обычного пользователя и откройте http://127.0.0.1:18765 на том же компьютере. Установка не запускает службу. По умолчанию охлаждение доступно только для чтения. Ручная регулировка PWM экспериментальная, запись проверена только на имитации оборудования. [Инструкция и меры предосторожности](https://github.com/BeeHiveTeam/ryujin-linux-panel/blob/v0.1.0-beta/README.ru.md).
