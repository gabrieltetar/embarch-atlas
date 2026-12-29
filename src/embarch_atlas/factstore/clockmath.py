"""The clock an SPI or I2C master puts on its bus, worked out from what the firmware writes.

Only sums a reference manual states: a PLL's output, a bus prescaler, an I2C timing register. Each returns None where a term is missing or
the family's clock tree is not one of those written down here: the reader then says so, and no rate is guessed.
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any, Callable, Mapping

PLL_R = ("STM32G0", "STM32G4", "STM32L4", "STM32L5", "STM32WB", "STM32WL")      # SYSCLK is the PLL's R output
PLL_P = ("STM32F2", "STM32F4", "STM32F7")                                       # SYSCLK is its P output
PLAIN_M = PLL_P + ("STM32L4", "STM32L5")                                        # the HAL takes PLLM as the number itself
SPI_ON_APB = PLL_R + PLL_P + ("STM32C0", "STM32F0", "STM32F1", "STM32F3", "STM32L0", "STM32L1")      # no kernel clock of its own
I2C_ON_APB = PLL_R + ("STM32F7", "STM32C0", "STM32L0")                           # what its kernel clock mux selects out of reset
H743 = ("stm32h742", "stm32h743", "stm32h750", "stm32h753")     # the clock tree `Registers` follows
ANFOFF = 12                                     # in I2C_CR1: the analog filter is off
DIVIDER = re.compile(r"DIV_?(\d+)$")
ANALOG_FILTER = Fraction(50, 10 ** 9)           # the least delay the I2C analog filter adds to an edge


def divider(expr: str | None, value: Any, plain: bool = False) -> int | None:
    """What a HAL divider divides by: its name says, `RCC_HCLK_DIV4`; its value does only where the HAL takes the number itself."""
    m = DIVIDER.search(str(expr or ""))
    if m:
        return int(m[1]) or None
    return value if plain and type(value) is int and value > 0 else None


def hal_sysclk(family: str, said: Callable[[str], tuple[str | None, Any]], oscillator: Callable[[str], int | None]) -> Fraction | None:
    """SYSCLK of the structures given to HAL_RCC_OscConfig and HAL_RCC_ClockConfig. `said` gives a member's text and value."""
    source = str(said("SYSCLKSource")[0] or "")
    m = re.match(r"^RCC_SYSCLKSOURCE_(HSI|HSE|PLLCLK)$", source)
    if not m:
        return None
    if m[1] != "PLLCLK":
        f, div = oscillator(m[1]), divider(*said("HSIDiv")) if m[1] == "HSI" and said("HSIDiv")[0] else 1
        return Fraction(f, div) if f and div else None
    out = "R" if family.startswith(PLL_R) else "P" if family.startswith(PLL_P) else None
    feed = re.match(r"^RCC_PLLSOURCE_(HSI|HSE)$", str(said("PLL.PLLSource")[0] or ""))
    if out is None or not feed or not str(said("PLL.PLLState")[0] or "").endswith("_ON"):
        return None
    f, n = oscillator(feed[1]), said("PLL.PLLN")[1]
    by, last = divider(*said("PLL.PLLM"), family.startswith(PLAIN_M)), divider(*said(f"PLL.PLL{out}"))
    return Fraction(f * n, by * last) if f and type(n) is int and n > 0 and by and last else None


def i2c_rate(timing: int, kernel: Fraction, filtered: bool = True) -> Fraction | None:
    """The fastest SCL a TIMINGR value gives: both periods, and the least synchronisation the peripheral adds to each edge. The rise and the
    fall of the line only slow it down."""
    if not kernel:
        return None
    period = ((timing >> 8 & 0xFF) + (timing & 0xFF) + 2) * ((timing >> 28) + 1) / kernel
    return 1 / (period + 2 * (2 / kernel + (ANALOG_FILTER if filtered else 0)))


def hertz(rate: Fraction | None) -> str | None:
    return None if not rate else f"{int(rate)} Hz"      # a fraction of a hertz is no part of a finding


class Registers:
    """The kernel clocks of an STM32H742/743/750/753, from its RCC registers as the init code leaves them (RM0433, reset and clock control)."""

    def __init__(self, field: Callable[[str, str], int | None], oscillator: Callable[[str], int | None]):
        self.field, self.oscillator, self.used = field, oscillator, set()

    def get(self, register: str, name: str) -> int:
        value = self.field(register, name)
        if value is None:
            raise KeyError(f"{register}.{name}")
        self.used.add(register)
        return value

    def root(self, name: str) -> Fraction:
        f = self.oscillator(name)
        if not f:
            raise KeyError(name)
        return Fraction(f, 1 << self.get("CR", "HSIDIV")) if name == "HSI" else Fraction(f)

    def pll(self, n: int, out: str) -> Fraction:
        source = {0: "HSI", 1: "CSI", 2: "HSE"}.get(self.get("PLLCKSELR", "PLLSRC"))
        m = self.get("PLLCKSELR", f"DIVM{n}")
        if source is None or not m or not self.get("CR", f"PLL{n}ON") or not self.get("PLLCFGR", f"DIV{out}{n}EN"):
            raise KeyError(f"PLL{n}")
        by = Fraction(self.get(f"PLL{n}DIVR", f"DIVN{n}") + 1)
        if self.get("PLLCFGR", f"PLL{n}FRACEN"):
            by += Fraction(self.get(f"PLL{n}FRACR", f"FRACN{n}"), 8192)
        return self.root(source) / m * by / (self.get(f"PLL{n}DIVR", f"DIV{out}{n}") + 1)

    @staticmethod
    def ahb(code: int) -> int:
        return 1 if code < 8 else (2, 4, 8, 16, 64, 128, 256, 512)[code - 8]

    def hclk(self) -> Fraction:
        source = {0: "HSI", 1: "CSI", 2: "HSE"}.get(self.get("CFGR", "SW"))
        sysclk = self.pll(1, "P") if self.get("CFGR", "SW") == 3 else self.root(source or "")
        return sysclk / self.ahb(self.get("D1CFGR", "D1CPRE")) / self.ahb(self.get("D1CFGR", "HPRE"))

    def pclk(self, n: int) -> Fraction:
        code = self.get("D2CFGR", f"D2PPRE{n}")
        return self.hclk() / (1 if code < 4 else 2 << (code - 4))

    def per(self) -> Fraction:
        return self.root({0: "HSI", 1: "CSI", 2: "HSE"}.get(self.get("D1CCIPR", "CKPERSEL"), ""))

    def kernel(self, periph: str) -> Fraction | None:
        """What clocks SPI1 to SPI5 or I2C1 to I2C3; None for another peripheral, or a source that is a pin or off."""
        try:
            if re.fullmatch(r"SPI[123]", periph):
                at = self.get("D2CCIP1R", "SPI123SEL")
                return (self.pll(1, "Q") if at == 0 else self.pll(2, "P") if at == 1 else self.pll(3, "P") if at == 2
                        else self.per() if at == 4 else None)
            if re.fullmatch(r"SPI[45]", periph):
                at = self.get("D2CCIP1R", "SPI45SEL")
                return (self.pclk(2) if at == 0 else self.pll(2, "Q") if at == 1 else self.pll(3, "Q") if at == 2
                        else self.root({3: "HSI", 4: "CSI", 5: "HSE"}.get(at, "")))
            if re.fullmatch(r"I2C[123]", periph):
                at = self.get("D2CCIP2R", "I2C123SEL")
                return self.pclk(1) if at == 0 else self.pll(3, "R") if at == 1 else self.root({2: "HSI", 3: "CSI"}[at])
        except KeyError:
            return None
        return None


def spi_rate(registers: Mapping[str, int], kernel: Fraction | None) -> Fraction | None:
    """An H7 SPI master's clock: its kernel clock through the CFG1 prescaler. None for a slave, whose clock comes in on its pin."""
    if not kernel or registers.get("CFG1") is None or not registers.get("CFG2", 0) >> 22 & 1:
        return None
    return kernel / (2 << (registers["CFG1"] >> 28 & 7))
