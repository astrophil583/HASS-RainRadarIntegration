# Changelog

## 1.1.0

**Intensity values change.** 1.0.0 misread the radar colours: very weak echoes could be reported as 65 dBZ, and moderate rain as 15 dBZ. Values now follow RainViewer's official palette. If you set your own threshold, or have automations based on intensity, please review them.

- The default threshold is now 0 dBZ, so weak echoes are still reported. Entries still using the old default (10) are moved to 0 automatically; other values are kept.
- New arrival estimate ![BETA](https://img.shields.io/badge/BETA-orange), based on how the whole rain area moves. It is now optional: off for new entries, on for existing ones.
- When the radar image cannot be downloaded, entities become unavailable instead of reporting no rain.
- Fewer requests to RainViewer: each radar tile is downloaded only once.
- Requires Home Assistant 2024.4 or later.
