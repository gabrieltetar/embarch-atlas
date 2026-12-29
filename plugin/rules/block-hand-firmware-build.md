---
name: block-hand-firmware-build
enabled: true
event: bash
action: block
pattern: ^(?![\s\S]*\bEMBARCH_HAND_BUILD=1\b)(?![\s\S]*(?:\s-b|--board)(?:\s+|=)\S*(?:native_sim|native_posix|qemu_|unit_testing))[\s\S]*?(?:^|[;&|(`]\s*|\$\(\s*|\n\s*)(?:\w+=(?:"[^"]*"|'[^']*'|\S*)\s+|(?:sudo|env|nohup|setsid|exec|time|command)\s+(?:-\S+\s+)*|timeout\s+(?:-\S+\s+)*\S+\s+)*(?:[^\s"';&|]*/)?(?:west\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*build\b(?![^;&|\n]*\s(?:-t|--target)(?:\s+|=)(?:menuconfig|guiconfig|hardenconfig|traceconfig|initlevels|ram_report|rom_report|footprint|clean|pristine|help|usage)\b)|stm32cubeidec?(?:\.exe)?\s[^;&|]*headlessbuild\b)
---

embarch-atlas: denied. Build with the `embarch-api` tool `build` or `build_and_flash`: the atlas loads that build. If the tool cannot, put `EMBARCH_HAND_BUILD=1` in front; it is logged.
