---
name: block-hand-firmware-flash
enabled: true
event: bash
action: block
pattern: ^(?![\s\S]*\bEMBARCH_HAND_BUILD=1\b)[\s\S]*?(?:^|[;&|(`]\s*|\$\(\s*|\n\s*)(?:\w+=(?:"[^"]*"|'[^']*'|\S*)\s+|(?:sudo|env|nohup|setsid|exec|time|command)\s+(?:-\S+\s+)*|timeout\s+(?:-\S+\s+)*\S+\s+)*(?:[^\s"';&|]*/)?(?:west\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*flash\b|nrfjprog(?:\.exe)?\s[^;&|]*--program|nrfutil\s[^;&|]*\bprogram\b|probe-rs\s+(?:download|run|flash)\b|pyocd\s+(?:flash|load)\b|openocd\s[^;&|]*\bprogram\b|STM32_Programmer_CLI(?:\.exe)?\s[^;&|]*\s-(?:w|d|-write|-download)\b)
---

embarch-atlas: denied. Flash with the `embarch-api` tool `flash` or `build_and_flash`: it holds the bench, and the atlas loads its build.
