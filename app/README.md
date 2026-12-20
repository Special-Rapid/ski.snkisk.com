# Android collection contract

MainActivity registers eight optional sensors on a dedicated handler thread at a requested 20 ms interval. Each sensor can be active, unsupported or failed. No events for two seconds triggers a per-stream warning. A foreground exit stops the session. Actual rates and availability vary by device.

Session writes app-private directories with a random ID, metadata.json (monotonic ns and UTC anchor), sensor-capabilities.json and CSV files. Treat ns as integers, including when importing into JavaScript. Measurement and receipt offsets share the start anchor. Native values are space-separated in SensorEvent order, in the device frame. Acceleration, linear acceleration and gravity use m/s², gyroscope rad/s, magnetic field µT and pressure hPa. Rotation vectors preserve native components and any supplied heading accuracy. Game rotation uses a relative reference. No body alignment is assumed.

The writer flushes every second while scheduled. A gap over 250 ms is a diagnostic hint, not proof of loss. Duplicate and reversed timestamps are retained. The terminal end.json records stopped, interrupted or error. Without a terminal file the exporter marks the session unclean. Treat its last row as potentially incomplete. A flush does not guarantee persistence across power loss. Export streams a ZIP to the chosen document provider and keeps the original even on failure.

Run the root verification command before changes. Exercise start, stop, Home interruption, process termination and ZIP integrity on an emulator. Use synthetic samples in CI. Real device timing and screen-off collection require separate validation.
